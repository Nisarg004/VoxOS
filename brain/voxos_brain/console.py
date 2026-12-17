"""What the app's Console, Settings and Onboarding ask the brain (PRD §11.2, ADR-0012).

- `runs.query` → `runs.result`: recent tasks from the task store, measured stats, one task's detail.
- `config.get` / `config.set` → `config.result`: config.toml as a flat list of settings. The brain owns the
  file (ADR-0004): only keys listed here as editable can change, every change is validated (all or nothing),
  and safety-critical values (§5.4 thresholds, preview time, off-by-default flags) are shown read-only.
- `providers.check` → `provider.status`: keys found and cloud reachable now (no paid call). The local selector
  is never loaded just for a check.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.risk import RiskGate
from voxos_brain.config import Config, config_path, logs_dir, save_config
from voxos_brain.ipc.codec import Message, encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.memory.entities import MemoryStore
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.providers.sarvam import SarvamSpeech
from voxos_brain.providers.secrets import default_secrets
from voxos_brain.schemas.generated.common import BrainMode, Risk
from voxos_brain.schemas.generated.ipc.config_result import ConfigResult, Setting, SettingKind
from voxos_brain.schemas.generated.ipc.config_set import ConfigSet
from voxos_brain.schemas.generated.ipc.memory_forget import MemoryForget
from voxos_brain.schemas.generated.ipc.memory_result import MemoryEntity, MemoryPhrase, MemoryResult
from voxos_brain.schemas.generated.ipc.privacy_delete import PrivacyDelete
from voxos_brain.schemas.generated.ipc.privacy_query import PrivacyQuery
from voxos_brain.schemas.generated.ipc.privacy_result import (
    AppPolicyRule,
    AuditStatus,
    DataStore,
    PrivacyResult,
)
from voxos_brain.schemas.generated.ipc.provider_status import (
    ProviderComponent,
    ProviderComponentStatus,
    ProviderLocation,
    ProviderStatus,
)
from voxos_brain.schemas.generated.ipc.runs_query import RunsQuery
from voxos_brain.schemas.generated.ipc.runs_result import RunDetail, RunRow, RunsResult, RunStats
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.data import Paths, delete_all, inventory
from voxos_brain.trust.recorder import replay

log = logging.getLogger("voxos.console")

ENDED = ("done", "failed", "cancelled")
NEEDS_YOU = ("paused", "waiting_user")


@dataclass(frozen=True)
class Spec:
    key: str
    section: str
    label: str
    help: str = ""
    editable: bool = True
    restart: bool = False
    min: float | None = None
    max: float | None = None


# What Settings shows, in order. Anything not listed is not shown (and cannot be set from the app).
SPECS: tuple[Spec, ...] = (
    Spec(
        "mode",
        "Brain",
        "Brain mode",
        "Hybrid (recommended): cloud planner, local Laya decisions when installed, "
        "with a cloud second opinion. "
        "Cloud: cloud for every component. Local-only is not available (ADR-0007).",
        restart=True,
    ),
    Spec(
        "voice.language",
        "Voice",
        "Language you speak",
        "hi-IN also understands Hinglish and English (codemix).",
    ),
    Spec("voice.stt_mode", "Voice", "Transcription", "codemix keeps English words in Roman script."),
    Spec("voice.hands_free_during_runs", "Voice", "Listen for “ruko” during runs"),
    Spec("voice.hands_free_answers", "Voice", "Answer questions by voice without the hotkey"),
    Spec("voice.earcons", "Voice", "Earcons", "Short sounds for listening, done, needs you, stopped."),
    Spec("voice.speak", "Voice", "Spoken replies", "auto: only when the words add something."),
    Spec("voice.tts_speaker", "Voice", "Voice (Bulbul speaker)"),
    Spec("voice.tts_pace", "Voice", "Speaking pace", min=0.5, max=2.0),
    Spec(
        "voice.ptt_hotkey",
        "Voice",
        "Push-to-talk hotkey",
        "Set by the app (VOXOS_PTT_HOTKEY).",
        editable=False,
    ),
    Spec(
        "providers.tts", "Providers", "Speech output", "sarvam (Bulbul) or the Mac's own voice.", restart=True
    ),
    Spec("models.planner", "Providers", "Planner model", editable=False),
    Spec("models.second_opinion", "Providers", "Second opinion", editable=False),
    Spec("models.laya_checkpoint", "Providers", "Local decision model", editable=False),
    Spec("models.sarvam_stt", "Providers", "Speech-to-text", editable=False),
    Spec("models.sarvam_tts", "Providers", "Text-to-speech", editable=False),
    Spec(
        "openrouter.data_collection",
        "Privacy & data",
        "Cloud data collection",
        "deny: only providers that don't train on prompts.",
        restart=True,
    ),
    Spec("openrouter.zdr", "Privacy & data", "Zero data retention only", restart=True),
    Spec("privacy.tasks_days", "Privacy & data", "Keep task history (days)", min=1, max=3650),
    Spec("privacy.decisions_days", "Privacy & data", "Keep decision log (days)", min=1, max=3650),
    Spec("privacy.audit_days", "Privacy & data", "Keep audit log (days)", min=1, max=3650),
    Spec("privacy.batches_days", "Privacy & data", "Keep batch checkpoints (days)", min=1, max=3650),
    Spec("privacy.logs_days", "Privacy & data", "Keep logs (days)", min=1, max=365),
    Spec(
        "flags.run_recorder",
        "Privacy & data",
        "Record runs (screen)",
        "Records the screen during each run for replay in Runs. Blank while a password field has focus.",
    ),
    Spec("recorder.batches", "Privacy & data", "Record batch runs", "On by default (PRD §8)."),
    Spec(
        "agents.allow_control",
        "Privacy & data",
        "Let other agents use VoxOS (MCP)",
        "Claude Code, Codex or Cursor can ask VoxOS to do things; you confirm each task here first.",
        restart=True,
    ),
    Spec("privacy.recordings_days", "Privacy & data", "Keep run recordings (days)", min=1, max=365),
    Spec("budgets.max_steps", "Run limits", "Steps per task", min=1, max=200),
    Spec("budgets.wall_time_s", "Run limits", "Time per task (s)", min=30, max=3600),
    Spec("budgets.cost_limit_usd", "Run limits", "Cloud cost per task (USD)", min=0.05, max=10),
    Spec(
        "timeouts.confirm_ms",
        "Run limits",
        "Question timeout (ms)",
        "No answer = cancel.",
        restart=True,
        min=10_000,
        max=300_000,
    ),
    Spec("logging.level", "Advanced", "Log level", restart=True),
    *(
        Spec(
            f"thresholds.{k}",
            "Advanced",
            label,
            "Tuned only by evals (PRD §5.4).",
            editable=False,
        )
        for k, label in (
            ("act_direct_p", "Act directly at p ≥"),
            ("act_direct_margin", "…with margin ≥"),
            ("act_verified_p", "Act with extra check at p ≥"),
            ("ambiguity_gap", "Ask when the top two are within"),
            ("max_candidates", "Options per decision"),
        )
    ),
    Spec(
        "timeouts.preview_ms", "Advanced", "Target preview (ms)", "Shown before every action.", editable=False
    ),
    Spec(
        "flags.speculative_execution", "Advanced", "Speculative execution", "Off (PRD §6.5).", editable=False
    ),
    Spec("flags.wake_word", "Advanced", "Wake word", "Off (PRD §3).", editable=False),
)
SPEC_BY_KEY = {s.key: s for s in SPECS}


def _get(cfg: Config, key: str) -> Any:
    obj: Any = cfg
    for part in key.split("."):
        obj = getattr(obj, part)
    return obj


def _choices(cfg: Config, key: str) -> list[str] | None:
    parts = key.split(".")
    model: Any = cfg
    for part in parts[:-1]:
        model = getattr(model, part)
    field = type(model).model_fields[parts[-1]]
    args = getattr(field.annotation, "__args__", None)
    if args and all(isinstance(a, str) for a in args):
        return list(args)
    return None


def _kind(value: Any, choices: list[str] | None) -> SettingKind:
    if choices:
        return SettingKind.choice
    if isinstance(value, bool):
        return SettingKind.bool
    if isinstance(value, int):
        return SettingKind.int
    if isinstance(value, float):
        return SettingKind.number
    return SettingKind.string


def settings(cfg: Config) -> list[Setting]:
    out = []
    for s in SPECS:
        v = _get(cfg, s.key)
        ch = _choices(cfg, s.key)
        if s.key == "mode":
            ch = [m.value for m in BrainMode]
        out.append(
            Setting(
                key=s.key,
                section=s.section,
                label=s.label,
                help=s.help or None,
                value=v,
                kind=_kind(v, ch),
                choices=ch,
                min=s.min,
                max=s.max,
                editable=s.editable,
                restart=s.restart or None,
            )
        )
    return out


class SettingsError(ValueError):
    pass


def apply_changes(cfg: Config, changes: list[tuple[str, Any]], path: Path) -> list[str]:
    """Validate every change, write config.toml, update the live config. Returns keys needing a restart.
    Raises SettingsError (nothing written) on the first invalid change."""
    data = cfg.model_dump()
    for key, value in changes:
        spec = SPEC_BY_KEY.get(key)
        if spec is None or not spec.editable:
            raise SettingsError(f"{key} can't be changed from the app")
        if isinstance(value, bool) != isinstance(_get(cfg, key), bool):
            raise SettingsError(f"{key}: wrong type")
        if isinstance(value, int | float) and not isinstance(value, bool):
            if (spec.min is not None and value < spec.min) or (spec.max is not None and value > spec.max):
                raise SettingsError(f"{key}: must be between {spec.min:g} and {spec.max:g}")
        node = data
        parts = key.split(".")
        for part in parts[:-1]:
            node = node[part]
        node[parts[-1]] = value
    try:
        new = Config.model_validate(data)
    except ValidationError as e:
        first = e.errors()[0]
        raise SettingsError(f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']}") from e
    save_config(new, path)
    # Live: the services hold this same Config object, so later reads see the new values.
    for key, _ in changes:
        parts = key.split(".")
        target: Any = cfg
        source: Any = new
        for part in parts[:-1]:
            target, source = getattr(target, part), getattr(source, part)
        setattr(target, parts[-1], getattr(source, parts[-1]))
    return [k for k, _ in changes if SPEC_BY_KEY[k].restart]


# ---------------------------------------------------------------------------------------------- runs
def _local_midnight_ms(now: float) -> int:
    d = datetime.fromtimestamp(now)
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def query_runs(
    db: Path, *, limit: int = 50, task_id: str | None = None, now: float | None = None
) -> RunsResult:
    now = now or time.time()
    week = int((now - 7 * 86400) * 1000)
    if not db.exists():
        return RunsResult(
            runs=[],
            stats=RunStats(today=0, week_total=0, week_done=0, week_failed=0, week_cancelled=0, needs_you=0),
        )
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT task_id, status, goal, state, message, created_ms, updated_ms FROM tasks "
            "ORDER BY updated_ms DESC LIMIT ?",
            (limit,),
        ).fetchall()
        recent = con.execute(
            "SELECT status, created_ms, updated_ms FROM tasks WHERE created_ms >= ?", (week,)
        ).fetchall()
        needs = con.execute("SELECT COUNT(*) FROM tasks WHERE status IN (?, ?)", NEEDS_YOU).fetchone()[0]
        detail_row = (
            con.execute(
                "SELECT task_id, status, goal, state, message FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if task_id
            else None
        )
    finally:
        con.close()
    runs = []
    for tid, status, goal, state, message, created, updated in rows:
        data = _checkpoint(state)
        runs.append(
            RunRow(
                task_id=tid,
                title=goal[:120],
                status=status,
                message=message,
                created_ms=created,
                updated_ms=updated,
                verified_steps=int(data.get("verified_steps", 0)) if data else None,
                intent=data.get("intent") if data else None,
                bundle_id=data.get("bundle_id") if data else None,
            )
        )
    counts = {s: 0 for s in ENDED}
    done_s: list[float] = []
    for status, created, updated in recent:
        if status in counts:
            counts[status] += 1
        if status == "done":
            done_s.append((updated - created) / 1000)
    ended = sum(counts.values())
    stats = RunStats(
        today=sum(1 for _, c, _u in recent if c >= _local_midnight_ms(now)),
        week_total=len(recent),
        week_done=counts["done"],
        week_failed=counts["failed"],
        week_cancelled=counts["cancelled"],
        week_success_rate=round(counts["done"] / ended, 4) if ended else None,
        week_median_done_s=round(statistics.median(done_s), 1) if done_s else None,
        needs_you=needs,
    )
    detail = None
    if detail_row is not None:
        tid, status, goal, state, message = detail_row
        st = json.loads(state)
        data = _checkpoint(state) or {}
        b = st.get("budget") or {}
        detail = RunDetail(
            task_id=tid,
            goal=goal,
            status=status,
            message=message,
            steps=[str(x) for x in data.get("done", [])],
            notes=[str(x) for x in data.get("notes", [])][-10:],
            steps_used=b.get("steps_used"),
            retries_used=b.get("retries_used"),
            elapsed_s=b.get("elapsed_s"),
            cost_used_usd=b.get("cost_used_usd"),
            bundle_id=data.get("bundle_id"),
            mode=st.get("mode"),
        )
    return RunsResult(runs=runs, stats=stats, detail=detail)


def _batch_runs(home: Path) -> list[tuple[RunRow, RunDetail]]:
    """Batch runs (ADR-0017) for the Runs list: they live in their own checkpoints, not in the task store."""
    from voxos_brain.skills.batch import BatchState

    out = []
    for p in sorted((home / "batches").glob("b-*.json")):
        try:
            st = BatchState.from_json(p.read_text(encoding="utf-8"))
            updated = int(p.stat().st_mtime * 1000)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        c = st.counts()
        status = "paused" if st.stopped else ("done" if st.output_path else "running")
        title = f"Batch: {st.skill}, {len(st.rows)} rows of {Path(st.input_path).name}"
        message = f"{c['done']} done, {c['parked']} need you, {c['failed']} failed, {c['pending']} pending"
        row = RunRow(
            task_id=st.batch_id,
            title=title[:120],
            status=status,
            message=message,
            created_ms=st.created_ms,
            updated_ms=updated,
            verified_steps=c["done"],
            intent="batch",
        )
        detail = RunDetail(
            task_id=st.batch_id,
            goal=title,
            status=status,
            message=message,
            steps=[f"Row {r.index}: {r.status}" + (f" ({r.notes})" if r.notes else "") for r in st.rows],
        )
        out.append((row, detail))
    return out


def runs_with_replay(home: Path, *, limit: int = 50, task_id: str | None = None) -> RunsResult:
    """`runs.query`: tasks and batch runs, newest first; with task_id, its detail + timeline + recording."""
    res = query_runs(home / "tasks.db", limit=limit, task_id=task_id)
    batches = _batch_runs(home)
    if batches:
        rows = sorted([*res.runs, *(r for r, _ in batches)], key=lambda r: r.updated_ms, reverse=True)
        res.runs = rows[:limit]
    if task_id is not None:
        detail = res.detail or next((d for r, d in batches if r.task_id == task_id), None)
        if detail is not None:
            events, recording = replay(home, task_id)
            detail.timeline = events or None
            detail.recording = recording
        res.detail = detail
    return res


def _checkpoint(state: str) -> dict[str, Any] | None:
    try:
        cp = json.loads(state).get("checkpoint") or {}
    except (ValueError, AttributeError):
        return None
    data = cp.get("data")
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------------------------- service
class ConsoleService:
    def __init__(
        self,
        server: BrainServer,
        cfg: Config,
        *,
        home: Path,
        providers: Callable[[], ProviderSet | None] = lambda: None,
        cfg_path: Path | None = None,
        logs: Path | None = None,
        busy: Callable[[], bool] = lambda: False,
    ) -> None:
        self.server = server
        self.logs = logs or logs_dir()
        self.busy = busy
        self.cfg = cfg
        self.home = home
        self.cfg_path = cfg_path or config_path()
        self._providers = providers
        server.on("runs.query", self._on_runs)
        server.on("config.get", self._on_config_get)
        server.on("config.set", self._on_config_set)
        server.on("providers.check", self._on_providers)
        server.on("privacy.query", self._on_privacy)
        server.on("privacy.delete", self._on_privacy_delete)
        server.on("memory.query", self._on_memory)
        server.on("memory.forget", self._on_memory_forget)

    async def _reply(self, conn: ServerConnection, msg: Message, type_: str, payload: Any) -> None:
        await conn.send(encode(type_, payload, reply_to=msg.id))

    async def _on_runs(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, RunsQuery)
        q = msg.payload
        res = await asyncio.to_thread(runs_with_replay, self.home, limit=q.limit or 50, task_id=q.task_id)
        await self._reply(conn, msg, "runs.result", res)

    def _config_result(self, *, error: str | None = None, restart: list[str] | None = None) -> ConfigResult:
        return ConfigResult(
            path=str(self.cfg_path), settings=settings(self.cfg), error=error, restart_required=restart
        )

    async def _on_config_get(self, msg: Message, conn: ServerConnection) -> None:
        await self._reply(conn, msg, "config.result", self._config_result())

    async def _on_config_set(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, ConfigSet)
        changes = [(c.key, c.value) for c in msg.payload.changes]
        try:
            restart = apply_changes(self.cfg, changes, self.cfg_path)
        except SettingsError as e:
            log.info("config.set refused", extra={"error": str(e)})
            await self._reply(conn, msg, "config.result", self._config_result(error=str(e)))
            return
        log.info("config.set", extra={"keys": [k for k, _ in changes]})
        await self._reply(conn, msg, "config.result", self._config_result(restart=restart))

    # ------------------------------------------------------------------ Privacy & data (PRD §8, ADR-0018)
    def privacy(
        self, *, verify: bool, deleted: dict[str, int] | None = None, error: str | None = None
    ) -> PrivacyResult:
        paths = Paths(self.home, self.logs)
        stores = [
            DataStore(
                key=i.key,
                label=i.label,
                location=str(i.location),
                size_bytes=i.size_bytes,
                items=i.items,
                retention_days=i.retention_days,
                oldest_ms=i.oldest_ms,
                note=i.note,
            )
            for i in inventory(paths, self.cfg)
        ]
        records = next((i.items or 0 for i in stores if i.key == "audit"), 0)
        status = AuditStatus(verified=False, records=records)
        if verify and paths.audit.exists():
            audit = AuditLog(paths.audit)
            try:
                v = audit.verify()
            finally:
                audit.close()
            status = AuditStatus(verified=True, ok=v.ok, records=v.records, reason=v.reason)
        gate = RiskGate.load(self.home)
        rules = [
            AppPolicyRule(bundle_id=b, verb=verb, risk=Risk(level))
            for b, verbs in sorted(gate.app_policy.items())
            for verb, level in sorted(verbs.items())
        ]
        return PrivacyResult(
            stores=stores,
            audit=status,
            app_policy=rules,
            policy_file=str(self.home / "app_policy.toml"),
            deleted=deleted,
            error=error,
        )

    async def _on_privacy(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, PrivacyQuery)
        try:
            res = await asyncio.to_thread(self.privacy, verify=bool(msg.payload.verify_audit))
        except Exception as e:  # a malformed app_policy.toml must not hide the inventory
            log.exception("privacy.query failed")
            res = PrivacyResult(
                stores=[], audit=AuditStatus(verified=False, records=0), app_policy=[], error=str(e)
            )
        await self._reply(conn, msg, "privacy.result", res)

    async def _on_privacy_delete(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, PrivacyDelete)
        if self.busy():
            res = await asyncio.to_thread(
                self.privacy, verify=False, error="A task is running. Stop it first, then delete."
            )
            await self._reply(conn, msg, "privacy.result", res)
            return
        from voxos_brain.browser.profile import quit_browser

        deleted = await asyncio.to_thread(delete_all, Paths(self.home, self.logs), quit_browser=quit_browser)
        res = await asyncio.to_thread(self.privacy, verify=True, deleted=deleted)
        await self._reply(conn, msg, "privacy.result", res)

    # ------------------------------------------------------------------ Memory (PRD §11.2, ADR-0020)
    def memory(self, *, forget: MemoryForget | None = None) -> MemoryResult:
        store = MemoryStore(self.home / "memory.db")
        try:
            forgotten = None
            if forget is not None:
                forgotten = 0
                if forget.entity_id is not None:
                    forgotten += int(store.forget(forget.entity_id))
                if forget.phrase:
                    forgotten += store.forget_phrase(forget.phrase)
            return MemoryResult(
                entities=[
                    MemoryEntity(
                        id=e.id,
                        kind=e.kind,
                        name=e.name,
                        aliases=e.aliases,
                        attrs={k: str(v) for k, v in e.attrs.items()} or None,
                        origin=e.origin,
                    )
                    for e in store.entities()
                ],
                phrases=[
                    MemoryPhrase(
                        phrase=p.phrase,
                        entity_id=p.entity.id,
                        entity=p.entity.name,
                        picks=p.picks,
                        learned=p.learned,
                    )
                    for p in store.phrases()
                ],
                forgotten=forgotten,
            )
        finally:
            store.close()

    async def _on_memory(self, msg: Message, conn: ServerConnection) -> None:
        res = await asyncio.to_thread(self.memory)
        await self._reply(conn, msg, "memory.result", res)

    async def _on_memory_forget(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, MemoryForget)
        if self.busy():
            res = await asyncio.to_thread(self.memory)
            res.error = "A task is running. Stop it first, then forget."
        else:
            res = await asyncio.to_thread(self.memory, forget=msg.payload)
        log.info("memory.forget", extra={"forgotten": res.forgotten})
        await self._reply(conn, msg, "memory.result", res)

    async def _on_providers(self, msg: Message, conn: ServerConnection) -> None:
        await self._reply(conn, msg, "provider.status", await self.check_providers())

    async def check_providers(self) -> ProviderStatus:
        live = self._providers()
        fresh = None
        comps: list[ProviderComponentStatus] = []
        try:
            ps = live
            if ps is None:
                # Not built yet (no command so far): build the cloud clients only for the check.
                fresh = ps = build_providers(self.cfg)
            for comp, p in (
                (ProviderComponent.planner, ps.planner),
                (ProviderComponent.second_opinion, ps.second_opinion),
            ):
                h = await p.health()
                comps.append(_status(comp, h.provider, h.location, h.ok, h.detail))
            sel = ps.selector
            loaded = bool(getattr(sel, "loaded", False))
            comps.append(
                _status(
                    ProviderComponent.selector,
                    getattr(sel, "name", "laya") if sel is not None else "none",
                    "local",
                    True,
                    "not installed: the second opinion decides"
                    if sel is None
                    else ("loaded" if loaded else "loads on the first command"),
                )
            )
        finally:
            if fresh is not None:
                with contextlib.suppress(Exception):
                    await fresh.aclose()
        speech = SarvamSpeech(
            default_secrets(), stt_model=self.cfg.models.sarvam_stt, tts_model=self.cfg.models.sarvam_tts
        )
        try:
            h = await speech.health()
        finally:
            await speech.aclose()
        comps.append(_status(ProviderComponent.stt, "sarvam", "cloud", h.ok, h.detail))
        tts_local = self.cfg.providers.tts == "avspeech"
        comps.append(
            _status(
                ProviderComponent.tts,
                "avspeech" if tts_local else "sarvam",
                "local" if tts_local else "cloud",
                True if tts_local else h.ok,
                "the Mac's own voice" if tts_local else h.detail,
            )
        )
        return ProviderStatus(mode=BrainMode(self.cfg.mode), components=comps)


def _status(
    comp: ProviderComponent, provider: str, location: str, ok: bool, detail: str | None
) -> ProviderComponentStatus:
    return ProviderComponentStatus(
        component=comp,
        provider=provider,
        location=ProviderLocation(location),
        healthy=ok,
        detail=detail,
        fallback_active=False,
    )
