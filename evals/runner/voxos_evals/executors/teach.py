"""Teach executor (Phase 6, ADR-0016): teach a task by demonstration, validate it, replay it with new values.

Per case, through the real app (`VoxOS --attach-brain`) on bench-native:
1. start a teach session (the app's recorder), demonstrate the task like a person (`demonstrator`), narrate,
   stop; 2. compile → review (accepted as compiled) → the "put it back" question resets the bench → the
   validation run in watch mode (the simulated user says yes to every step); 3. reset the bench and replay the
   now-active skill with the case's new parameter values. Only the replay is judged (the bench record is reset
   before it); the case fails if the skill didn't become active or the parameters aren't the expected ones.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from voxos_brain.brain import tiers
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent
from voxos_brain.skills.batch import BatchError, BatchRunner
from voxos_brain.skills.heal import Healer
from voxos_brain.skills.invoke import SkillLibrary, SkillRun
from voxos_brain.skills.replay import ReplayRefused, ReplayResult, SkillReplayer
from voxos_brain.skills.store import SkillStore
from voxos_brain.skills.teach import READY_PREFIX, AcceptingReviewer, Teacher, TeachSession

from ..bench import BenchClient
from ..demonstrator import DemoError, Demonstrator
from ..models import Case, Preconditions
from . import ExecResult, SkipCase
from .scripted import BUNDLES, ScriptedExecutor, hid_idle_seconds, wait_for_idle


class _SimUser:
    """Says yes; at "put the app back" it resets the bench to the case's start (as the user would)."""

    def __init__(self, reset: Any) -> None:
        self.reset = reset
        self.confirms: list[ConfirmRequest] = []

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        self.confirms.append(req)
        if req.request_id.startswith(READY_PREFIX):
            self.reset()
            await asyncio.sleep(0.8)  # the bench redraws
        return True

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        return None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        return False

    async def tell(self, text: str, *, task_id: str) -> None:
        pass


class TeachExecutor(ScriptedExecutor):
    name = "teach"

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self._tmp = tempfile.TemporaryDirectory(prefix="voxos-teach-")
        self.store = SkillStore(Path(self._tmp.name) / "skills")
        self._session: TeachSession | None = None
        self._prov: ProviderSet | None = None
        self._server.on("teach.event", self._on_event)

    async def _on_event(self, msg: Message, conn: object) -> None:
        if self._session is not None and isinstance(msg.payload, TeachEvent):
            self._session.on_event(msg.payload)

    def close(self) -> None:
        super().close()
        self._tmp.cleanup()

    def execute(self, case: Case, bench: BenchClient) -> ExecResult:
        if case.teach is None:
            raise SkipCase("case has no teach spec")
        bundle = BUNDLES.get(case.bench)
        if case.bench != "native" or bundle is None:
            raise SkipCase("teach cases run on bench-native (web teaching comes later)")
        res = self._loop.run(self._execute(case, bench, bundle))
        if res.error:
            res.extra["environment"] = _environment(bundle)
        return res

    async def _execute(self, case: Case, bench: BenchClient, bundle: str) -> ExecResult:
        assert case.teach is not None
        res = ExecResult()
        senses = Senses(self._server)

        def reset() -> None:
            p = case.preconditions
            bench.reset(**p.reset_params())
            for s in case.setup:
                bench.oracle(s.body())

        # 1. Teach.
        idle_wait = wait_for_idle()
        session = TeachSession(self._server)
        self._session = session
        t0 = time.perf_counter()
        try:
            await session.start(bundle)
            demo = Demonstrator(senses, bundle, lambda text: session.add_narration(text))
            for step in case.teach.demo:
                await demo.do(step)
        except DemoError as e:
            res.error = f"demonstration failed: {e}"
            await session.stop(drain_s=0)
            # Everything so far was the simulated person teaching, not VoxOS: never judged as VoxOS's actions.
            res.user_seqs = {int(ev.get("seq", 0)) for ev in bench.state().get("events", [])}
            return res
        finally:
            rec = await session.stop()
            self._session = None
        teach_ms = (time.perf_counter() - t0) * 1000

        # 2. Compile → review → validation run.
        user = _SimUser(reset)
        teacher = Teacher(
            self._server, self.store, user, AcceptingReviewer(), senses=senses, preview_ms=self.preview_ms
        )
        t1 = time.perf_counter()
        out = await teacher.finish(rec, title=case.teach.title)
        validate_ms = (time.perf_counter() - t1) * 1000
        skill = out.skill
        res.extra = {
            "teach": {
                "events": [e.kind.value for e in rec.events],
                # The raw recording (bench test data only; secure fields never carry values).
                "recording": [e.model_dump(mode="json", exclude_none=True) for e in rec.events],
                "narration": len(rec.narration),
                "status": out.status,
                "message": out.message,
                "warnings": out.warnings,
                "step_warnings": out.compiled.step_warnings if out.compiled else {},
                "steps": [
                    {"id": s.id, "goal": s.goal, "action": s.action.type.value, "post": s.postcondition.type.value}
                    for s in (skill.steps if skill else [])
                ],
                "params": {p.name: p.example for p in (skill.params if skill else [])},
                "demo_ms": round(teach_ms),
                "validate_ms": round(validate_ms),
                "idle_wait_s": round(idle_wait, 2),
            }
        }
        if skill is None or out.status != "active":
            res.error = f"skill not active after validation: {out.status}: {out.message}"
            return res
        # The case names replay values by element id; find the parameter the compiler made for each.
        by_id: dict[str, str] = {}
        for st in skill.steps:
            t = st.action.target.fingerprint if st.action.target is not None else None
            m = re.fullmatch(r"\{([a-z][a-z0-9_]*)\}", st.action.value or "")
            if t is not None and t.identifier and m:
                by_id[t.identifier] = m.group(1)
        missing = sorted(set(case.teach.params) - set(by_id))
        extra = sorted({p.name for p in skill.params} - {by_id[i] for i in case.teach.params if i in by_id})
        if missing or extra:
            res.error = f"parameters: not detected for {missing}, unexpected {extra}"
            return res
        values = {by_id[i]: v for i, v in case.teach.params.items()}
        prov = await self._providers()
        library = SkillLibrary(self.store, prov.planner, min_score=self.cfg.thresholds.skill_reuse_similarity)
        healer = Healer.for_models(prov.planner, prov.second_opinion, self.cfg.thresholds, shadow=prov.selector)

        def replayer() -> SkillReplayer:
            return SkillReplayer(self._server, user, senses=senses, preview_ms=self.preview_ms, healer=healer)

        asked_before = len(user.confirms)  # validation questions aren't the judged replay's

        def record_confirmations() -> None:
            res.confirmations = [
                {"kind": c.kind.value if c.kind else "risk", "title": c.title, "confirmed": True}
                for c in user.confirms[asked_before:]
            ]

        # 3. The judged part, on a fresh bench: the replay's own preconditions (an app update), if any.
        replay_reset = case.teach.replay_on or case.preconditions

        def reset_replay() -> None:
            bench.reset(**{**case.preconditions.reset_params(), **_set(replay_reset)})
            for s in case.setup:
                bench.oracle(s.body())

        reset_replay()
        await asyncio.sleep(0.8)
        wait_for_idle()
        res.extra["idle_before_replay_s"] = hid_idle_seconds()
        if case.teach.batch is not None:
            return await self._batch(case, skill, library, replayer, res)
        if case.teach.command is not None:
            inv = await library.prepare(case.teach.command, bundle_id=bundle)
            res.extra["invoke"] = {
                "matched": inv.skill.skill if inv else None,
                "score": inv.score if inv else None,
                "values": inv.values if inv else None,
                "missing": inv.missing if inv else None,
                "rejected": inv.rejected if inv else None,
                "fill_ms": round(inv.latency_ms) if inv else None,
                "cost_usd": inv.cost_usd if inv else None,
            }
            if inv is None or not inv.ready or inv.skill.skill != skill.skill:
                res.error = f"command → skill: not invoked ({res.extra['invoke']})"
                return res
            if inv.values != values:
                res.error = f"command → skill: filled {inv.values}, expected {values}"
                return res
        try:
            run = await library.run(skill.skill, values, replayer())
        except ReplayRefused as e:
            res.error = f"replay refused: {e}"
            return res
        res.extra["replay"] = self._replay_extra(run)
        record_confirmations()
        if not run.result.ok:
            res.error = f"replay {run.result.status.value}: {run.result.error}"
            self._fill(res, [run.result])
            return res
        if case.teach.replay_on is None:
            self._fill(res, [run.result])
            return res
        # Self-healing: run once more on a fresh copy of the updated app. The bandit now chooses between the
        # stale version and the healed one; this second run is the one judged (both must succeed). The healing
        # run's own events are judged for wrong/unsafe actions too.
        res.prior_events = list(bench.state().get("events", []))
        reset_replay()
        await asyncio.sleep(0.8)
        wait_for_idle()
        try:
            again = await library.run(skill.skill, values, replayer())
        except ReplayRefused as e:
            res.error = f"second replay refused: {e}"
            return res
        res.extra["replay_again"] = self._replay_extra(again)
        record_confirmations()
        res.extra["versions"] = [
            {
                "version": v.version,
                "status": v.status.value if v.status else None,
                "healed_from": v.provenance.healed_from,
                "stats": v.stats.model_dump(exclude_none=True) if v.stats else None,
            }
            for v in self.store.versions(skill.skill)
        ]
        self._fill(res, [run.result, again.result])
        if not again.result.ok:
            res.error = f"second replay {again.result.status.value}: {again.result.error}"
        return res

    @staticmethod
    def _replay_extra(run: SkillRun) -> dict[str, Any]:
        r = run.result
        return {
            "version": run.version.version,
            "healed_version": run.healed_version.version if run.healed_version else None,
            "status": r.status.value,
            "error": r.error,
            "interrupt": r.interrupt,
            "latency_ms": round(r.latency_ms),
            "cost_usd": round(r.cost_usd, 5),
            "heals": r.heal_log,
            "steps": [
                {
                    "id": s.step_id,
                    "outcome": s.outcome.value,
                    "attempts": s.attempts,
                    "error": s.error,
                    "tiers": s.tiers,
                }
                for s in r.steps
            ],
            "tier_audit": [f"{s.step_id}: {v}" for s in r.steps for v in tiers.audit(s.tiers)],
        }

    @staticmethod
    def _fill(res: ExecResult, runs: list[ReplayResult]) -> None:
        steps = [s for r in runs for s in r.steps]
        res.steps_taken = len(steps)
        res.first_try_ok = [s.first_try_ok for s in steps]
        lat: dict[str, list[float]] = {"replay_total": [r.latency_ms for r in runs]}
        for s in steps:
            for k, v in s.latency_ms.items():
                lat.setdefault(f"step_{k}", []).append(v)
        res.stage_latency_ms = lat

    async def _batch(
        self,
        case: Case,
        skill: Skill,
        library: SkillLibrary,
        replayer: Callable[[], SkillReplayer],
        res: ExecResult,
    ) -> ExecResult:
        spec = case.teach.batch if case.teach else None
        assert spec is not None
        folder = Path(self._tmp.name) / f"batch-{case.id}"
        folder.mkdir(parents=True, exist_ok=True)
        src = folder / spec.file
        _write_table(src, spec.headers, spec.rows)
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        user = _SimUser(lambda: None)
        runner = BatchRunner(library, user, replayer, home=Path(self._tmp.name))
        try:
            plan = runner.plan(skill.skill, src)
        except BatchError as e:
            res.error = f"batch: {e}"
            return res
        if not await runner.confirm(plan, task_id=case.id):
            res.error = "batch: mapping not confirmed"
            return res
        out = await runner.run(runner.start(plan))
        rows = out.state.rows
        res.steps_taken = sum(len(r.first_try_ok) for r in rows)
        res.first_try_ok = [ok for r in rows for ok in r.first_try_ok]
        res.stage_latency_ms = {"row_replay": [float(r.replay_ms) for r in rows if r.replay_ms is not None]}
        got = _read_statuses(out.output) if out.output else []
        res.extra["batch"] = {
            "mapping": {k: plan.table.headers[v] for k, v in plan.columns.mapping.items()},
            "readback": [f.model_dump(exclude_none=True) for f in user.confirms[-1].readback or []],
            "rows": [
                {"row": r.index, "status": r.status, "notes": r.notes, "replay_ms": r.replay_ms, "version": r.version}
                for r in rows
            ],
            "output": out.output.name if out.output else None,
            "output_statuses": got,
            "summary": out.summary,
            "tier_audit": [v for r in rows for t in r.tiers for v in tiers.audit(t)],
            "batch_ms": round(out.latency_ms),
        }
        problems: list[str] = []
        if hashlib.sha256(src.read_bytes()).hexdigest() != digest:
            problems.append("the input file changed")
        if out.output is None or out.output.resolve() == src.resolve():
            problems.append("no separate output file")
        if got != list(spec.expect):
            problems.append(f"output statuses {got}, expected {list(spec.expect)}")
        if [r.status for r in rows] != list(spec.expect):
            problems.append(f"row statuses {[r.status for r in rows]}")
        if problems:
            res.error = "batch: " + "; ".join(problems)
        return res

    async def _providers(self) -> ProviderSet:
        if self._prov is None:
            self._prov = build_providers(self.cfg)
            self._stack.push_async_callback(self._prov.aclose)
            preload = getattr(self._prov.selector, "preload", None)
            if preload is not None:
                await preload()
        return self._prov


def _set(p: Preconditions) -> dict[str, Any]:
    return {k: v for k, v in p.reset_params().items() if v is not None}


def _write_table(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    if path.suffix == ".csv":
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
        return
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(headers)
    for r in rows:
        ws.append(r)
    wb.save(path)


def _read_statuses(path: Path) -> list[str]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = list(next(it))
        col = header.index("status")
        return [str(r[col]) for r in it]
    finally:
        wb.close()


def _environment(bundle: str) -> dict[str, Any]:
    """What the Mac looked like when a case failed (S14: telling input on the Mac from VoxOS bugs)."""
    from AppKit import NSRunningApplication, NSWorkspace  # type: ignore[import-untyped]

    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    running = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
    return {
        "hid_idle_s": hid_idle_seconds(),
        "frontmost": front.bundleIdentifier() if front is not None else None,
        "bench_running": [int(a.processIdentifier()) for a in running],
    }
