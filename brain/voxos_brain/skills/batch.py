"""Batch mode (PRD §7.4, flow F, ADR-0017): run a skill once per row of a CSV/XLSX file.

- The file is read **directly** (csv / openpyxl), never through the GUI. The first non-empty row is the
  header.
- Columns are mapped to the skill's parameters deterministically (header words vs. the parameter's name and
  field label, a few synonyms, and the type of the sample values); the mapping and the first row are shown for
  confirmation (`confirm.request`, kind `batch`) before anything runs. A parameter without a column stops the
  batch before it starts.
- Each row: its values are checked first; a row that needs a person is **parked** (missing or mistyped
  value, a card/account number, a value that makes a step riskier than the skill allows, a handoff during
  the replay) and the others continue. Every row's outcome is checkpointed
  (`<support>/batches/<id>.json`, atomic, 0600), so a stopped batch resumes at the first unfinished row.
- Output: a **new** XLSX next to the input (never the input itself) with the input columns plus `status`,
  `values`, `verified_at`, `run_id`, `notes`; then a spoken + visual summary.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from voxos_brain.loops.conversation import Conversation
from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.schemas.generated.skill import SkillParam
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.recorder import RunRecorder
from voxos_brain.trust.redaction import Vault

from .invoke import STRICT_TYPES, SkillLibrary, value_fits
from .replay import ReplayRefused, SkillReplayer

log = logging.getLogger("voxos.skills.batch")

MAX_ROWS = 1000
OUT_COLUMNS = ("status", "values", "verified_at", "run_id", "notes")
FINAL = ("done", "failed", "parked")
_WORD = re.compile(r"[a-z0-9ऀ-ॿ]+")
# Words a header may use for a parameter's field (beyond the field's own words).
SYNONYMS: dict[str, set[str]] = {
    "name": {"client", "customer", "party", "full", "naam"},
    "email": {"mail", "e", "emailid"},
    "phone": {"mobile", "tel", "telephone", "contact", "number"},
    "category": {"type", "kind", "class", "group", "entity"},
    "note": {"notes", "comment", "remark", "remarks", "memo", "message"},
    "date": {"day", "dated", "on"},
    "amount": {"value", "total", "sum", "rs", "inr"},
}


class BatchError(Exception):
    """The batch can't start (unreadable file, a parameter without a column, too many rows)."""


@dataclass
class Table:
    path: Path
    headers: list[str]
    rows: list[list[str]]


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(timespec="minutes")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_table(path: Path) -> Table:
    """The first sheet (XLSX) or the file (CSV): header row + data rows as strings; empty rows skipped."""
    suffix = path.suffix.lower()
    raw: list[list[str]] = []
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            raw = [[c.strip() for c in row] for row in csv.reader(f)]
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            raw = [[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    else:
        raise BatchError(f"{path.name}: only .csv and .xlsx files are supported")
    filled = [i for i, r in enumerate(raw) if any(c for c in r)]
    if not filled:
        raise BatchError(f"{path.name} is empty")
    headers = [h or f"Column {i + 1}" for i, h in enumerate(raw[filled[0]])]
    # Blank rows before the first and after the last data row are layout; a blank row between data rows is a
    # row (it gets parked: "no <field>"), never silently dropped.
    data = [i for i in filled[1:]]
    body = raw[data[0] : data[-1] + 1] if data else []
    rows = [(r + [""] * len(headers))[: len(headers)] for r in body]
    if len(rows) > MAX_ROWS:
        raise BatchError(f"{path.name} has {len(rows)} rows; batches are limited to {MAX_ROWS}")
    return Table(path, headers, rows)


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _param_words(p: SkillParam) -> set[str]:
    words = _words(p.name.replace("_", " ")) | _words(p.label or "")
    for w in list(words):
        words |= SYNONYMS.get(w, set())
    words |= SYNONYMS.get(p.type.value, set()) | {p.type.value}
    return words


def _header_score(p: SkillParam, header: str, samples: Sequence[str]) -> float:
    hw = _words(header)
    if not hw:
        return 0.0
    words = _param_words(p)
    own = _words(p.name.replace("_", " ")) | _words(p.label or "")
    score = len(hw & words) / len(hw)
    if hw & own:
        score += 0.5  # the field's own word beats a synonym ("Client Name" → name, not category)
    vals = [s for s in samples if s.strip()]
    if p.type in STRICT_TYPES and vals:
        fit = sum(value_fits(v, p.type) for v in vals) / len(vals)
        if fit < 0.5:
            return 0.0  # an email parameter never maps to a column of names
        score += 0.5 * fit
    return round(score, 3)


@dataclass
class ColumnMap:
    mapping: dict[str, int]  # param name → column index
    unmapped: list[str]
    scores: dict[str, float] = field(default_factory=dict)


def map_columns(params: Sequence[SkillParam], table: Table, *, min_score: float = 0.5) -> ColumnMap:
    """Greedy best-first assignment, one column per parameter."""
    samples = [[r[i] for r in table.rows[:20]] for i in range(len(table.headers))]
    pairs = sorted(
        ((_header_score(p, h, samples[i]), p.name, i) for p in params for i, h in enumerate(table.headers)),
        reverse=True,
    )
    mapping: dict[str, int] = {}
    scores: dict[str, float] = {}
    used: set[int] = set()
    for score, name, i in pairs:
        if score < min_score or name in mapping or i in used:
            continue
        mapping[name], scores[name] = i, score
        used.add(i)
    return ColumnMap(mapping, [p.name for p in params if p.name not in mapping], scores)


def park_reason(skill: Skill, values: dict[str, str]) -> str | None:
    """Why a row needs a person before it can run, or None."""
    for p in skill.params:
        v = values.get(p.name, "")
        label = p.label or p.name
        if not v.strip():
            return f"no {label}"
        if Vault.blocked(Vault().redact(v)):
            return f"{label} looks like a card or account number: VoxOS never types those"
        if not value_fits(v, p.type):
            return f"'{v}' is not a valid {p.type.value} for {label}"
    return None


@dataclass
class BatchRow:
    index: int  # 1-based data row (the header is row 0)
    values: dict[str, str]
    status: str = "pending"  # pending | done | failed | parked
    notes: str = ""
    verified_at: str = ""
    run_id: str = ""
    version: int | None = None
    healed: bool = False
    replay_ms: float | None = None
    # Per replayed step: did its first chosen action pass (step accuracy), and its tier record.
    first_try_ok: list[bool] = field(default_factory=list)
    tiers: list[list[dict[str, Any]]] = field(default_factory=list)


@dataclass
class BatchState:
    batch_id: str
    skill: str
    input_path: str
    headers: list[str]
    mapping: dict[str, int]
    rows: list[BatchRow]
    created_ms: int
    output_path: str | None = None
    stopped: bool = False

    def counts(self) -> dict[str, int]:
        out = {k: 0 for k in ("done", "pending", "failed", "parked")}
        for r in self.rows:
            out[r.status] = out.get(r.status, 0) + 1
        return out

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @staticmethod
    def from_json(text: str) -> BatchState:
        d = json.loads(text)
        d["rows"] = [BatchRow(**r) for r in d["rows"]]
        return BatchState(**d)


class BatchStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, batch_id: str) -> Path:
        if not re.fullmatch(r"b-[0-9a-f]{12}", batch_id):
            raise ValueError(f"bad batch id {batch_id!r}")
        return self.root / f"{batch_id}.json"

    def save(self, st: BatchState) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        p = self.path(st.batch_id)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(st.to_json())
        os.replace(tmp, p)

    def load(self, batch_id: str) -> BatchState:
        return BatchState.from_json(self.path(batch_id).read_text(encoding="utf-8"))


def output_path(input_path: Path, now: dt.datetime | None = None) -> Path:
    now = now or dt.datetime.now()
    base = f"{input_path.stem} - VoxOS results {now:%Y-%m-%d %H%M}"
    out = input_path.with_name(base + ".xlsx")
    n = 2
    while out.exists():
        out = input_path.with_name(f"{base} ({n}).xlsx")
        n += 1
    return out


def write_output(st: BatchState, table: Table, path: Path) -> Path:
    import openpyxl

    if path.resolve() == table.path.resolve():
        raise BatchError("the output file must never be the input file")
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Results"
    ws.append([*table.headers, *OUT_COLUMNS])
    for row, r in zip(table.rows, st.rows, strict=True):
        values = "; ".join(f"{k}={v}" for k, v in r.values.items())
        ws.append([*row, r.status, values, r.verified_at, r.run_id, r.notes])
    tmp = path.with_name(f".{path.name}.tmp")
    wb.save(tmp)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


@dataclass
class BatchPlan:
    skill: Skill
    table: Table
    columns: ColumnMap


@dataclass
class BatchResult:
    state: BatchState
    output: Path | None
    summary: str
    latency_ms: float = 0.0


class BatchRunner:
    def __init__(
        self,
        library: SkillLibrary,
        conversation: Conversation,
        make_replayer: Callable[[], SkillReplayer],
        *,
        home: Path,
        say: Callable[[str], Awaitable[None]] | None = None,
        on_row: Callable[[BatchRow], Awaitable[None]] | None = None,
        audit: AuditLog | None = None,
        recorder: RunRecorder | None = None,
        bundle_id: str | None = None,
    ) -> None:
        self.audit = audit
        # The run recorder (ADR-0019): batch runs are recorded by default ([recorder] batches).
        self.recorder = recorder
        self.bundle_id = bundle_id
        self.library = library
        self.conversation = conversation
        self.make_replayer = make_replayer
        self.batches = BatchStore(home / "batches")
        self.say = say
        self.on_row = on_row

    def _audit(self, kind: str, task_id: str | None, data: dict[str, object]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.append(kind, data, task_id=task_id, actor="batch")
        except Exception:
            log.exception("audit append failed", extra={"kind": kind})

    def plan(self, slug: str, path: Path) -> BatchPlan:
        skill = self.library.store.active(slug)
        if skill is None:
            raise BatchError(f"no active skill named {slug}")
        table = read_table(path)
        if not table.rows:
            raise BatchError(f"{path.name} has no data rows")
        cols = map_columns(skill.params, table)
        if cols.unmapped:
            labels = ", ".join(
                next((p.label or p.name for p in skill.params if p.name == n), n) for n in cols.unmapped
            )
            raise BatchError(f"no column in {path.name} for: {labels}")
        return BatchPlan(skill, table, cols)

    async def confirm(self, plan: BatchPlan, *, task_id: str) -> bool:
        """The column → parameter mapping and the first row, for the user to approve (flow F)."""
        first = plan.table.rows[0]
        readback = [
            ReadbackField(
                label=f"{next((p.label or p.name) for p in plan.skill.params if p.name == name)} ←",
                value=f"{plan.table.headers[i]} (row 1: {first[i]})",
            )
            for name, i in plan.columns.mapping.items()
        ]
        req = ConfirmRequest(
            request_id=f"r-{uuid.uuid4().hex[:8]}",
            title=f"Run '{plan.skill.title or plan.skill.skill}' for {len(plan.table.rows)} rows of "
            f"{plan.table.path.name}?",
            kind=ConfirmKind.batch,
            risk=plan.skill.permissions.max_risk
            if plan.skill.permissions.max_risk != Risk.low
            else Risk.medium,
            readback=readback,
        )
        return await self.conversation.confirm(req, task_id=task_id)

    def start(self, plan: BatchPlan) -> BatchState:
        rows = [
            BatchRow(i + 1, {name: row[col] for name, col in plan.columns.mapping.items()})
            for i, row in enumerate(plan.table.rows)
        ]
        st = BatchState(
            batch_id=f"b-{uuid.uuid4().hex[:12]}",
            skill=plan.skill.skill,
            input_path=str(plan.table.path),
            headers=plan.table.headers,
            mapping=plan.columns.mapping,
            rows=rows,
            created_ms=int(time.time() * 1000),
        )
        self.batches.save(st)
        self._audit(
            "batch_start",
            st.batch_id,
            {
                "skill": st.skill,
                "file": Path(st.input_path).name,
                "rows": len(rows),
                "mapping": {k: st.headers[v] for k, v in st.mapping.items()},
            },
        )
        return st

    async def run(self, st: BatchState) -> BatchResult:
        """Every unfinished row, in order; checkpoint after each. Also resumes a stopped batch."""
        if self.recorder is None:
            return await self._run(st)
        # A resumed batch is a new segment: <batch>-r1.mov, ...
        n = len(list(self.recorder.home.glob(f"recordings/{st.batch_id}*.mov")))
        run_id = st.batch_id if n == 0 else f"{st.batch_id}-r{n}"
        async with self.recorder.recording(
            run_id, bundle_id=self.bundle_id, kind="batch", task_id=st.batch_id
        ):
            return await self._run(st)

    async def _run(self, st: BatchState) -> BatchResult:
        t0 = time.perf_counter()
        st.stopped = False
        for row in st.rows:
            if row.status in FINAL:
                continue
            await self._row(st, row)
            self.batches.save(st)
            self._audit(
                "batch_row",
                st.batch_id,
                {
                    "row": row.index,
                    "status": row.status,
                    "notes": row.notes,
                    "run_id": row.run_id,
                    "version": row.version,
                    "healed": row.healed,
                    "tiers": row.tiers,
                    "values": row.values,
                },
            )
            if self.on_row is not None:
                await self.on_row(row)
            if st.stopped:
                break
        table = read_table(Path(st.input_path))
        out: Path | None = None
        if not st.stopped:
            out = write_output(st, table, Path(st.output_path) if st.output_path else output_path(table.path))
            st.output_path = str(out)
            self.batches.save(st)
        c = st.counts()
        summary = (
            f"{'Batch stopped' if st.stopped else 'Batch finished'}: {c['done']} done, "
            f"{c['parked']} need you, "
            f"{c['failed']} failed, {c['pending']} pending."
            + (f" Results are in {out.name}." if out else " Say resume to continue.")
        )
        if self.say is not None:
            await self.say(summary)
        self._audit(
            "batch_end",
            st.batch_id,
            {"counts": c, "stopped": st.stopped, "output": out.name if out else None},
        )
        log.info("batch", extra={"batch": st.batch_id, **c})
        return BatchResult(st, out, summary, (time.perf_counter() - t0) * 1000)

    async def _row(self, st: BatchState, row: BatchRow) -> None:
        skill = self.library.store.active(st.skill)
        if skill is None:
            row.status, row.notes = "failed", "the skill has no active version"
            return
        why = park_reason(skill, row.values)
        if why is not None:
            row.status, row.notes = "parked", why
            return
        row.run_id = f"t-{uuid.uuid4().hex[:12]}"
        try:
            run = await self.library.run(st.skill, row.values, self.make_replayer(), task_id=row.run_id)
        except ReplayRefused as e:
            row.status, row.notes = "parked", str(e)
            return
        r = run.result
        row.version = (run.healed_version or run.version).version
        row.healed = run.healed_version is not None
        row.replay_ms = round(r.latency_ms)
        row.first_try_ok = [s.first_try_ok for s in r.steps]
        row.tiers = [list(s.tiers) for s in r.steps]
        if r.ok:
            row.status = "done"
            row.verified_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            row.notes = f"skill v{row.version}" + (" (healed)" if row.healed else "")
        elif r.status == TaskStatus.waiting_user:
            row.status, row.notes = "parked", r.error or "needs you"
        elif r.status == TaskStatus.paused or r.interrupt is not None:
            # The user stopped (voice, Esc, takeover): the row is redone on resume, the batch stops here.
            row.status, row.notes = "pending", f"stopped: {r.error or 'by you'}"
            st.stopped = True
        elif r.status == TaskStatus.cancelled:
            # A question in the row was declined (a handoff not done, a risky step not approved).
            row.status, row.notes = "parked", r.error or "not approved"
        else:
            row.status, row.notes = "failed", r.error or "failed"
