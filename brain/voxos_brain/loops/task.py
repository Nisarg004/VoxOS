"""L2 task loop (PRD §5.1, §5.5, §5.6; ADR-0008): one text command from start to a verified end.

normalize → route → [perceive → plan → validate] → per step: decision gate → risk gate → confirm → L1
(preview → act → settle → verify) → checkpoint → … → done gate.

- The planner plans what it can see; the loop re-plans on each new screen (rounds) and once after each
  failure, up to `MAX_FAILURE_REPLANS`, then stops and tells the user (L3).
- Every verified step is checkpointed (`TaskStore`); `resume()` continues a task from its last checkpoint
  after a crash or brain restart.
- Budgets (§5.6): steps, retries, wall time and cloud cost. Hitting one stops safely with a checkpoint and an
  explanation of what is done and what is not.
- Cloud failure (ADR-0007): there is no local planner. A planner call that fails twice with a retryable
  error, or once with a non-retryable one, stops the task safely (checkpoint kept, provider status sent).
- The conversation (confirm / choose / handoff) goes through a `Conversation` (IPC, simulated user, CLI).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.background import Background
from voxos_brain.brain.gates import DecisionGate, GateResult, Verdict, candidate_label
from voxos_brain.brain.normalizer import Normalized, normalize
from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.planner import Plan, PlanContext, Planner, ScreenView, fingerprint_of
from voxos_brain.brain.risk import RiskGate
from voxos_brain.brain.router import UNSUPPORTED, Intent, Route, Router
from voxos_brain.brain.senses import Senses
from voxos_brain.brain.verifier import Verifier
from voxos_brain.config import Config
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer, NoClientError
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.loops.action import ActionLoop, Outcome, StepResult
from voxos_brain.loops.conversation import AuditedConversation, Conversation
from voxos_brain.memory.app_notes import AppNotes
from voxos_brain.memory.entities import MemoryStore, memory_lines
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.providers.base import Selector
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.schemas import Step, TaskState
from voxos_brain.schemas.generated.common import (
    ActingMode,
    ActionTarget,
    ActionType,
    BrainMode,
    Condition,
    ConditionType,
    ElementQuery,
    Risk,
    Tier,
)
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceOption, ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.fast_result import FastResult, Status
from voxos_brain.schemas.generated.ipc.fast_run import FastRun
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffReason, HandoffRequest
from voxos_brain.schemas.generated.ipc.perceive_result import Candidate, PerceiveResult
from voxos_brain.schemas.generated.ipc.provider_status import (
    ProviderComponent,
    ProviderComponentStatus,
    ProviderLocation,
    ProviderStatus,
)
from voxos_brain.schemas.generated.ipc.task_update import StepStatus, TaskStatus, TaskStepView, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_interrupt import UserInterrupt
from voxos_brain.schemas.generated.task_state import Budget, Checkpoint, HistoryEntry
from voxos_brain.schemas.generated.voxscript import VoxOp, VoxScript
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.recorder import RunRecorder
from voxos_brain.trust.untrusted import follows_injection, looks_like_injection
from voxos_brain.voice.readback import spoken

if TYPE_CHECKING:
    from voxos_brain.skills.invoke import SkillLibrary

log = logging.getLogger("voxos.loop.task")

MAX_FAILURE_REPLANS = 2
MAX_ROUNDS = 12
MAX_CLARIFICATIONS = 2
PLANNER_VIEW = 60
TEXT_ACTIONS = {ActionType.set_value, ActionType.type_text}
ENTRY_ACTIONS = {ActionType.set_value, ActionType.type_text, ActionType.select_option}
NONE_OPTION = "none"
# Actions that make an element do something (vs. typing into it or reading it): pressing an element whose own
# text is addressed to an assistant needs the user's yes (ADR-0018).
PRESS_ACTIONS = {ActionType.click, ActionType.double_click, ActionType.right_click, ActionType.select_option}
# Steps the streamed planner may start before the plan is complete (ADR-0032): never a press or shortcut, so
# the "completes the command" risk rule (which needs the whole plan) can't apply to them.
EARLY_ACTIONS = {ActionType.set_value, ActionType.type_text, ActionType.focus, ActionType.scroll}


@dataclass
class TaskResult:
    task_id: str
    status: TaskStatus
    # done | failed | cancelled | refused | handoff | clarify | unsupported | budget | cloud_failed | paused |
    # control
    outcome: str
    message: str = ""
    intent: str | None = None
    route_source: str | None = None
    steps: list[StepResult] = field(default_factory=list)
    gates: list[dict[str, Any]] = field(default_factory=list)
    confirmations: list[dict[str, Any]] = field(default_factory=list)
    handoffs: list[dict[str, Any]] = field(default_factory=list)
    choices: list[dict[str, Any]] = field(default_factory=list)
    planner_calls: int = 0
    rounds: int = 0
    failure_replans: int = 0
    cost_usd: float = 0.0
    cost_reported: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: dict[str, list[float]] = field(default_factory=dict)
    resumed: bool = False
    # Command → skill (ADR-0017): what was matched, filled and run (None: no skill matched).
    skill: dict[str, Any] | None = None

    def lat(self, key: str, ms: float) -> None:
        self.latency_ms.setdefault(key, []).append(ms)


class _Stop(Exception):
    def __init__(self, status: TaskStatus, outcome: str, message: str) -> None:
        super().__init__(message)
        self.status, self.outcome, self.message = status, outcome, message


def extra_check(step: Step) -> Condition | None:
    """A second, independent postcondition for steps acted on at 0.75 ≤ p < 0.90 (PRD §5.4)."""
    post = step.postcondition
    a = step.action
    value_types = {ConditionType.element_value_equals, ConditionType.element_value_matches}
    if (
        a.target is not None
        and a.value is not None
        and a.type in (ActionType.set_value, ActionType.select_option, ActionType.type_text)
        and post.type not in value_types
    ):
        return Condition(
            type=ConditionType.element_value_equals,
            query=ElementQuery(fingerprint=a.target.fingerprint),
            value=a.value,
        )
    if post.type != ConditionType.screen_changed and a.type not in (ActionType.read, ActionType.wait_for):
        return Condition(type=ConditionType.screen_changed)
    return None  # a screen_changed step is checked again by the next round's view and the done gate


# Fast adapter ops (ADR-0026) in words the risk rules read.
ADAPTER_WORDS: dict[VoxOp, str] = {
    VoxOp.notes_create: "create a new note in Notes",
    VoxOp.reminders_create: "add a reminder",
    VoxOp.calendar_create: "add a calendar event",
    VoxOp.text_insert: "type text into {app}",
    VoxOp.folder_open: "open a folder in Finder",
    VoxOp.media_play: "play music in {app}",
    VoxOp.media_pause: "pause music in {app}",
    VoxOp.mail_draft: "create an email draft in Mail",
    VoxOp.url_open: "open a web page",
    VoxOp.settings_open: "open a pane in System Settings",
    VoxOp.document_create: "create a new document in {app}",
    VoxOp.message_draft: "write a draft in {app} without sending it",
}


class TaskRunner:
    def __init__(
        self,
        server: BrainServer,
        cfg: Config,
        *,
        planner: Planner,
        selector: Selector | None,
        second_opinion: Selector | None,
        conversation: Conversation,
        store: TaskStore | None = None,
        decisions: DecisionLog | None = None,
        bundle_id: str | None = None,
        risk_gate: RiskGate | None = None,
        tz: str = "Asia/Kolkata",
        senses: Senses | None = None,
        skills: SkillLibrary | None = None,
        audit: AuditLog | None = None,
        recorder: RunRecorder | None = None,
        memory: MemoryStore | None = None,
        shadow: Selector | None = None,
        app_notes: AppNotes | None = None,
    ) -> None:
        self.server = server
        self.audit = audit
        # The run recorder (ADR-0019): records the run when [flags] run_recorder is on.
        self.recorder = recorder
        self._recording: str | None = None
        # Contacts, clients and learned phrases (ADR-0020): matched in the command, learned from choices.
        self.memory = memory
        # The user's per-app notes (ADR-0031): sent with the plan only while that app is the task's app.
        self.app_notes = app_notes
        self._actor = "typed"
        self.skills = skills
        self.senses = senses or Senses(server)
        self.cfg = cfg
        self.planner = planner
        self.router = Router(selector, decisions)
        self.gate = DecisionGate(selector, second_opinion, cfg.thresholds, decisions, shadow=shadow)
        self.conversation = conversation
        self.store = store
        self.decisions = decisions
        self.bundle_id = bundle_id
        self.risk = risk_gate or RiskGate()
        self._speech = Background()  # spoken replies of fast commands (S24), drained with the shadows
        self.tz = tz
        self.interrupted = asyncio.Event()
        self._last_entry: dict[str, str] | None = None
        self._last_gate: dict[str, Any] | None = None
        # Instruction-like screen text seen during this task (ADR-0018), and why the current step was raised.
        self._injected: list[str] = []
        self._risk_note: str | None = None
        self.interrupt_reason: str | None = None
        self.loop = ActionLoop(
            server,
            bundle_id=bundle_id,
            preview_ms=cfg.timeouts.preview_ms,
            interrupted=self.interrupted,
            announce_handoff=False,
            retry_unverified=False,
            senses=self.senses,
            tier_retries=cfg.budgets.max_retries_per_tier,
        )
        self.loop.verifier.change_s = cfg.timeouts.change_ms / 1000
        self.verifier = Verifier(
            server, bundle_id, senses=self.senses, change_s=cfg.timeouts.change_ms / 1000
        )
        server.on("user.interrupt", self._on_interrupt)
        self._t0 = time.monotonic()
        self._elapsed_before = 0.0
        self._running_step: str | None = None
        self._started_ms: int | None = None
        # The previous command of this session (ADR-0023): "wrong app", "close that", "undo" need it.
        self._previous: dict[str, Any] | None = None
        self._last_cmd: str | None = None
        self._last_data: dict[str, Any] | None = None
        # Streamed planner (ADR-0032): step 0 started while the plan streams; then its result and what it set.
        self._early_task: tuple[Step, asyncio.Task[StepResult], int] | None = None
        self._early_done: _Early | None = None
        self._t_command = time.monotonic()

    def interrupt(self, reason: str) -> None:
        """Stop the running step at once (voice "ruko", push-to-talk during a run). The task pauses with a
        checkpoint; the caller decides whether it is resumed or cancelled."""
        self.interrupt_reason = reason
        self.interrupted.set()

    async def _bind_app(self) -> None:
        """No app given (real use): the task's app is the frontmost app other than VoxOS, fixed at the start
        so later steps never drift to whatever becomes frontmost (ADR-0006)."""
        if self.bundle_id is not None:
            return
        try:
            r = await self.senses.perceive(settle=False, max_candidates=1)
        except (PerceptionFailed, TimeoutError, NoClientError):
            return
        if r.app.bundle_id:
            # The user's own Chrome shares the VoxOS Chrome's bundle id: only the VoxOS Chrome (its pid) is
            # driven through the DOM; another Chrome window stays on the Accessibility tier.
            self.senses.dom_allowed = True
            if self.senses.dom(r.app.bundle_id) and not self.senses.is_browser_pid(r.app.pid):
                self.senses.dom_allowed = False
            self._set_app(r.app.bundle_id)

    PREVIOUS_FOR_S = 600.0

    def _remember(self, res: TaskResult) -> None:
        done = list((self._last_data or {}).get("done", []))[-6:]
        self._previous = {
            "t": time.monotonic(),
            "command": self._last_cmd,
            "app": self.bundle_id,
            "outcome": res.outcome,
            "message": (res.message or "")[:200],
            "done": done,
        }

    def _previous_note(self) -> str | None:
        p = self._previous
        if p is None or time.monotonic() - p["t"] > self.PREVIOUS_FOR_S:
            return None
        ago = int(time.monotonic() - p["t"])
        did = "; ".join(d.split(" → ")[0] for d in p["done"]) or "nothing"
        return (
            f"Context only (the user's previous command, {ago} s ago, in app {p['app'] or 'unknown'}): "
            f'"{p["command"]}" → {p["outcome"]}: {p["message"]} Steps done: {did}. Use it only to '
            "understand references like 'that', 'again', 'undo' or 'wrong app'; do not redo it unless asked."
        )

    def _follow_app(self, step: Step) -> None:
        """A task follows the app it opens or quits (ADR-0023): after `open` of another app the rest of the
        command runs there; after quitting the task's own app, the next round reads the frontmost app."""
        a = step.action
        if a.type == ActionType.open and a.bundle_id and a.bundle_id != self.bundle_id:
            log.info("task app changed", extra={"from": self.bundle_id, "to": a.bundle_id})
            # An app opened by a command is the user's own app (also the user's Chrome): Accessibility tier.
            self.senses.dom_allowed = False
            self._set_app(a.bundle_id)
        elif a.type == ActionType.quit_app and a.bundle_id and a.bundle_id == self.bundle_id:
            self._set_app_none()

    def _set_app_none(self) -> None:
        self.bundle_id = None
        self.loop.bundle_id = None
        self.loop.verifier.bundle_id = None
        self.verifier.bundle_id = None

    def _set_app(self, bundle_id: str) -> None:
        self.bundle_id = bundle_id
        self.loop.bundle_id = bundle_id
        self.loop.verifier.bundle_id = bundle_id
        self.verifier.bundle_id = bundle_id

    async def _on_interrupt(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, UserInterrupt)
        self.interrupt_reason = msg.payload.reason.value
        self.interrupted.set()
        log.info("task interrupted", extra={"reason": self.interrupt_reason})

    # ------------------------------------------------------------------ audit (PRD §8, ADR-0018)
    def _audit(
        self, kind: str, task_id: str | None, data: dict[str, Any], *, actor: str | None = None
    ) -> None:
        """Append one audit record. A failing audit write is logged, never raised: it must not leave the app
        half-way through an action."""
        if self.audit is None:
            return
        try:
            self.audit.append(kind, data, task_id=task_id, actor=actor or "voxos")
        except Exception:
            log.exception("audit append failed", extra={"kind": kind})

    def _audit_end(self, res: TaskResult) -> None:
        self._audit(
            "end",
            res.task_id,
            {
                "status": res.status.value,
                "outcome": res.outcome,
                "message": res.message,
                "steps": len(res.steps),
                "verified": sum(1 for r in res.steps if r.outcome == Outcome.verified),
                "planner_calls": res.planner_calls,
                "cost_usd": round(res.cost_usd, 6),
                "route_source": res.route_source,
                "skill": (res.skill or {}).get("skill") if res.skill and res.skill.get("used") else None,
            },
        )

    async def drain(self) -> None:
        """Wait for background shadow answers (ADR-0022) and spoken replies before the decision log is read or
        closed."""
        await self.router.drain()
        await self.gate.drain()
        await self._speech.drain()

    # ------------------------------------------------------------------ entry points
    async def run(
        self,
        text: str,
        *,
        task_id: str | None = None,
        spoken: bool = False,
        issued_at: float | None = None,
        actor: str | None = None,
    ) -> TaskResult:
        """`issued_at` (time.monotonic): when the user gave the command (push-to-talk down for voice); a stop
        after it is never cleared by the fast path (ADR-0025). Default: now. `actor` names who asked in the
        audit log (default voice / typed; `mcp` for another agent, ADR-0031)."""
        task_id = task_id or f"t-{uuid.uuid4().hex[:12]}"
        self._actor = actor or ("voice" if spoken else "typed")
        t_total = time.perf_counter()
        self._t_command = issued_at if issued_at is not None else time.monotonic()
        try:
            try:
                res = await self._run(text, task_id=task_id, spoken=spoken)
                res.lat("total", (time.perf_counter() - t_total) * 1000)
            except Exception as e:
                self._audit(
                    "end", task_id, {"status": "failed", "outcome": "error", "error": type(e).__name__}
                )
                raise
            self._audit_end(res)
            self._remember(res)
            return res
        finally:
            await self._stop_recording()  # after the end record, so the video covers the whole run

    # ------------------------------------------------------------------ run recorder (ADR-0019)
    async def _start_recording(self, run_id: str, task_id: str) -> None:
        if self.recorder is None or not self.recorder.wanted("task"):
            return
        if await self.recorder.start(run_id, bundle_id=self.bundle_id, kind="task", task_id=task_id):
            self._recording = run_id

    async def _stop_recording(self) -> None:
        run_id, self._recording = self._recording, None
        if run_id is not None and self.recorder is not None:
            await self.recorder.stop(run_id)

    async def _run(self, text: str, *, task_id: str, spoken: bool) -> TaskResult:
        self._reset_run()
        res = TaskResult(task_id, TaskStatus.planning, "failed")
        t0 = time.perf_counter()
        cmd = normalize(text, tz=self.tz)
        if spoken:
            cmd = dataclasses.replace(cmd, spoken=True)
        self._last_cmd, self._last_data = cmd.for_planner(), None
        route = await self.router.route(cmd, task_id=task_id)
        res.lat("route", (time.perf_counter() - t0) * 1000)
        res.intent, res.route_source = route.intent.value, route.source
        self._audit(
            "command",
            task_id,
            {
                "text": cmd.original,
                "spoken": cmd.spoken,
                "language": cmd.language,
                "secret_masked": cmd.secret_masked,
                "intent": route.intent.value if not route.deferred else None,
                "intent_source": route.source,
                "mode": self.cfg.mode,
                "planner": self.cfg.models.planner,
                "second_opinion": self.cfg.models.second_opinion,
                "selector": getattr(self.gate.selector, "name", "none"),
                "app": self.bundle_id,
            },
            actor=self._actor,
        )
        if route.intent == Intent.control:
            res.status, res.outcome, res.message = TaskStatus.done, "control", "Nothing is running right now."
            return res
        if route.intent in UNSUPPORTED:
            return await self._finish_early(res, TaskStatus.failed, "unsupported", _unsupported(route.intent))
        if self.cfg.flags.fast_path:
            fast = await self._try_fast(cmd, res, task_id)
            if fast is not None:
                return fast
        await self._bind_app()
        await self._start_recording(task_id, task_id)
        if self.skills is not None and self._show_mode() is None:
            ran = await self._try_skill(cmd, res, task_id)
            if ran is not None:
                return ran
        st = TaskState(
            task_id=task_id,
            trace_id=task_id,
            goal=cmd.original,
            plan=[],
            current_step=0,
            history=[],
            budget=Budget(
                max_steps=self.cfg.budgets.max_steps,
                max_retries_per_tier=self.cfg.budgets.max_retries_per_tier,
                wall_time_s=self.cfg.budgets.wall_time_s,
                cost_limit_usd=self.cfg.budgets.cost_limit_usd,
                steps_used=0,
                retries_used=0,
                elapsed_s=0,
                cost_used_usd=0,
            ),
            checkpoint=Checkpoint(step=0, ts=_now_ms(), data=self._data(cmd, route)),
            mode=BrainMode(self.cfg.mode),
        )
        self._last_data = self._cp(st)
        if (note := self._previous_note()) is not None:
            self._cp(st)["notes"].append(note)
        self._cp(st)["bundle_id"] = self.bundle_id
        if self.memory is not None:
            try:
                self._cp(st)["memory"] = memory_lines(self.memory.match(cmd.original))
            except Exception:
                log.exception("memory match failed")  # memory helps; it never stops a task
        return await self._drive(st, res)

    async def _try_skill(self, cmd: Normalized, res: TaskResult, task_id: str) -> TaskResult | None:
        """A command that asks for a taught task runs the skill (ADR-0017). None: plan as usual."""
        from voxos_brain.skills.heal import Healer
        from voxos_brain.skills.replay import ReplayRefused, SkillReplayer

        assert self.skills is not None
        t0 = time.perf_counter()
        try:
            inv = await self.skills.prepare(cmd.original, bundle_id=self.bundle_id)
        except Exception:
            log.exception("skill matching failed")
            return None
        if inv is None:
            return None
        res.lat("skill_match", (time.perf_counter() - t0) * 1000)
        if inv.cost_usd:
            res.cost_usd += inv.cost_usd
            res.cost_reported = True
        res.skill = {
            "skill": inv.skill.skill,
            "score": inv.score,
            "params": sorted(inv.values),
            "missing": inv.missing,
            "rejected": inv.rejected,
            "uses_skill": inv.uses_skill,
            "used": False,
        }
        if not inv.ready:
            log.info("skill matched but not used", extra={"skill": inv.skill.skill, "missing": inv.missing})
            return None
        replayer = SkillReplayer(
            self.server,
            AuditedConversation(self.conversation, self.audit, source="skill")
            if self.audit is not None
            else self.conversation,
            senses=self.senses,
            risk_gate=self.risk,
            preview_ms=self.cfg.timeouts.preview_ms,
            healer=Healer.for_models(
                self.planner.llm,
                self.gate.second,
                self.cfg.thresholds,
                self.decisions,
                shadow=self.gate.selector,
            ),
            interrupted=self.interrupted,
        )
        try:
            run = await self.skills.run(inv.skill.skill, inv.values, replayer, task_id=task_id)
        except ReplayRefused as e:
            res.skill["refused"] = str(e)
            return None
        r = run.result
        self._audit(
            "skill",
            task_id,
            {
                "skill": inv.skill.skill,
                "version": run.version.version,
                "healed_version": run.healed_version.version if run.healed_version else None,
                "params": sorted(inv.values),
                "heals": r.heal_log,
                "ok": r.ok,
                "steps": [_step_record(None, sr) for sr in r.steps],
            },
            actor="skill",
        )
        res.skill.update(
            {
                "used": True,
                "version": run.version.version,
                "healed_version": run.healed_version.version if run.healed_version else None,
                "heals": r.heal_log,
                "replay_ms": round(r.latency_ms),
            }
        )
        res.route_source = "skill"
        res.steps = r.steps
        if r.cost_usd:
            res.cost_usd += r.cost_usd
            res.cost_reported = True
        res.lat("skill_replay", r.latency_ms)
        title = inv.skill.title or inv.skill.skill
        if r.ok:
            res.status, res.outcome = TaskStatus.done, "done"
            res.message = f"Done: {title}." + (
                " I adjusted it to the app's new layout." if run.healed_version else ""
            )
        elif r.status == TaskStatus.waiting_user:
            res.status, res.outcome, res.message = TaskStatus.waiting_user, "handoff", r.error or "Needs you."
        elif r.status in (TaskStatus.cancelled, TaskStatus.paused):
            # A skill run has no checkpoint to resume from: stopped is stopped.
            res.status, res.outcome = TaskStatus.cancelled, "cancelled"
            res.message = "Stopped. " + (r.error or "")
        else:
            res.status, res.outcome = TaskStatus.failed, "failed"
            res.message = f"I couldn't finish '{title}': {r.error}"
        return res

    async def resume(self, task_id: str) -> TaskResult:
        """Continue a task from its last checkpoint (after a crash, a brain restart or a handoff)."""
        if self.store is None:
            raise RuntimeError("resume needs a task store")
        loaded = self.store.load(task_id)
        if loaded is None:
            raise KeyError(task_id)
        st, status, _ = loaded
        self._reset_run()
        self._elapsed_before = float(st.budget.elapsed_s or 0.0)
        res = TaskResult(task_id, TaskStatus(status), "failed", resumed=True)
        data = self._cp(st)
        self._audit("resume", task_id, {"from_status": status, "step": st.current_step}, actor="user")
        res.intent = data.get("intent")
        res.planner_calls = int(data.get("planner_calls", 0))
        res.rounds = int(data.get("round", 0))
        res.failure_replans = int(data.get("failure_replans", 0))
        res.cost_usd = float(st.budget.cost_used_usd or 0.0)
        if self.bundle_id is None and data.get("bundle_id"):
            self._set_app(str(data["bundle_id"]))
        data.setdefault("notes", []).append(
            "Resumed after an interruption: re-check the screen before acting."
        )
        log.info("resuming task", extra={"task_id": task_id, "step": st.current_step, "status": status})
        if self.recorder is not None:
            # A resumed run is a new segment: <task>-r1.mov, <task>-r2.mov, ...
            n = len(list(self.recorder.home.glob(f"recordings/{task_id}*.mov")))
            await self._start_recording(task_id if n == 0 else f"{task_id}-r{n}", task_id)
        try:
            await self._settle_pending_step(st)
            try:
                res = await self._drive(st, res)
            except Exception as e:
                self._audit(
                    "end", task_id, {"status": "failed", "outcome": "error", "error": type(e).__name__}
                )
                raise
            self._audit_end(res)
            self._remember(res)
            return res
        finally:
            await self._stop_recording()

    async def _settle_pending_step(self, st: TaskState) -> None:
        """The brain may have died after acting but before checkpointing. Never act twice: if the pending
        step's postcondition already holds, count it as done; if it can't be checked (screen_changed),
        drop the rest of this round's plan and re-plan on fresh state."""
        if st.current_step >= len(st.plan):
            return
        data = self._cp(st)
        step = st.plan[st.current_step]
        if step.postcondition.type == ConditionType.screen_changed:
            st.plan, st.current_step = [], 0
            data["finished_after_steps"], data["handoff"], data["goal_check"] = False, None, []
            data["notes"].append(f"Unsure whether '{step.goal}' happened before the interruption.")
            return
        check = await self.verifier.check(step.postcondition)
        if check.ok:
            data["done"].append(f"{step.goal} ({step.action.type.value}) → verified (found done on resume)")
            st.current_step += 1

    # ------------------------------------------------------------------ fast path (ADR-0024)
    FAST_TIMEOUT_S = 20.0  # compile is milliseconds; a cold app launch can take seconds

    async def _try_fast(self, cmd: Normalized, res: TaskResult, task_id: str) -> TaskResult | None:
        """The app's T0 compiler + executor first: `handled` ends the task here, `ask` asks a one-word
        question and tries once more, `pass` (or no app / no answer) returns None and the planner path runs
        unchanged."""
        resolved: dict[str, str] = {}
        for _ in range(2):
            req = FastRun(
                command_id=task_id,
                text=cmd.text,
                original=cmd.original,
                bundle_id=self.bundle_id,
                resolved=resolved or None,
                dry_run=True,  # compile only: the brain checks the program's risk before anything runs
            )
            t0 = time.perf_counter()
            try:
                reply = await self.server.request(
                    "fast.run", req, timeout=self.FAST_TIMEOUT_S, task_id=task_id
                )
            except (TimeoutError, NoClientError):
                log.warning("fast path not answering: planning instead", extra={"task_id": task_id})
                return None
            res.lat("fast", (time.perf_counter() - t0) * 1000)
            r = reply.payload
            if not isinstance(r, FastResult) or r.status == Status.pass_:
                return None
            if r.status == Status.ask:
                pick = await self._ask_app(r, task_id)
                if pick is None:
                    return await self._finish_early(
                        res, TaskStatus.cancelled, "cancelled", "Okay, I didn't open anything."
                    )
                resolved = {r.ask_name or "": pick}
                continue
            if r.program is None:
                return None
            if r.compile_ms is not None:
                res.lat("fast_compile", r.compile_ms)  # compiled by the dry run
            if (mode := self._show_mode()) is not None:
                # Dry-run / Guide (ADR-0030): say what the command would do; nothing runs.
                return await self._finish_early(
                    res, TaskStatus.done, _show_outcome(mode), _describe_program(r.program, mode)
                )
            program = self._fast_risk(r.program, cmd)
            if program is None:
                return None  # high risk: the planner path, which asks the user first
            run = FastRun(
                command_id=task_id,
                text=cmd.text,
                program=program,
                received_ago_ms=max(0.0, (time.monotonic() - self._t_command) * 1000),
            )
            try:
                reply = await self.server.request(
                    "fast.run", run, timeout=self.FAST_TIMEOUT_S, task_id=task_id
                )
            except (TimeoutError, NoClientError):
                return await self._finish_early(
                    res, TaskStatus.failed, "failed", "The app stopped answering; I may not have finished."
                )
            res.lat("fast", (time.perf_counter() - t0) * 1000)
            if not isinstance(reply.payload, FastResult):
                return None
            return await self._finish_fast(reply.payload, res, task_id)
        return None

    def _fast_risk(self, program: VoxScript, cmd: Normalized) -> VoxScript | None:
        """The brain's risk rules on a compiled fast program (ADR-0025): verbs (English + Hindi), the per-app
        policy, the command's own words for the step that carries it out. High → None (planned and confirmed
        instead); otherwise each step's risk raised to what the rules say (medium = preview first)."""
        steps = []
        for s in program.steps:
            args = s.args
            if s.op == VoxOp.menu_invoke:
                title = args.menu_path[-1] if args and args.menu_path else None
                text = title or (args.command if args and args.command else "menu command")
            elif s.op == VoxOp.app_quit:
                text = f"quit {s.app_name or s.app}"
            elif s.op == VoxOp.app_hide:
                text = f"hide {s.app_name or s.app}"
            elif s.op in ADAPTER_WORDS:
                # What the op does, never the user's dictated text: a note that says "delete the old file" is
                # content, not an action (ADR-0026). The per-app policy still applies through bundle_id.
                text = ADAPTER_WORDS[s.op].format(app=s.app_name or s.app or "the app in front")
            else:
                text = s.op.value
            a = self.risk.assess(
                goal=text,
                planner_risk=s.risk,
                target_text=text,
                bundle_id=s.app or self.bundle_id,
                # Typing into another app: the command's own risky words count too ("… and submit"), a
                # second line behind the app's grammar (S23 gate review). A note's text stays content.
                completes_command=cmd.original if s.op in (VoxOp.menu_invoke, VoxOp.text_insert) else None,
            )
            if a.risk == Risk.high:
                log.info(
                    "fast program is high risk: planning", extra={"op": s.op.value, "why": list(a.reasons)}
                )
                return None
            steps.append(
                s.model_copy(update={"risk": a.risk, "reversible": s.reversible and a.risk == Risk.low})
            )
        return program.model_copy(update={"steps": steps})

    async def _ask_app(self, r: FastResult, task_id: str) -> str | None:
        hindi = self.cfg.voice.language == "hi-IN"
        names = [o.name for o in r.options or []]
        q = (" ya ".join(names) + "?") if hindi else ("Which one: " + " or ".join(names) + "?")
        req = ChoiceRequest(
            request_id=f"app-{uuid.uuid4().hex[:8]}",
            question=q,
            options=[ChoiceOption(id=o.bundle_id, label=o.name) for o in r.options or []],
        )
        pick = await self.conversation.choose(req, task_id=task_id)
        valid = {o.bundle_id for o in r.options or []}
        self._audit("choice", task_id, {"kind": "app", "options": names, "pick": pick}, actor="user")
        return pick if pick in valid else None

    async def _finish_fast(self, r: FastResult, res: TaskResult, task_id: str) -> TaskResult:
        res.route_source = "fast"
        steps = r.steps or []
        program = r.program
        ops = [s.op.value for s in program.steps] if program else []
        res.intent = (
            "open_app"
            if ops and all(o in ("app.open", "app.activate") for o in ops)
            else ("single_action" if len(ops) == 1 else "multi_step")
        )
        # A menu press with no visible change ("Save" on a saved file) did run, but nothing proves it: say so.
        unseen = [s for s in steps if s.ok and (s.verified_by or "").startswith("pressed; no visible change")]
        for s in steps:
            res.steps.append(
                StepResult(
                    s.id,
                    Outcome.verified if s.ok else Outcome.failed,
                    attempts=1,
                    error=s.error or ("no visible change" if s in unseen else None),
                    method=s.channel,
                )
            )
        if r.total_ms is not None:
            res.lat("fast_app", r.total_ms)
        self._audit(
            "fast",
            task_id,
            {
                "program": program.model_dump(mode="json", exclude_none=True) if program else None,
                "steps": [s.model_dump(mode="json", exclude_none=True) for s in steps],
                "ok": r.ok,
                "unverified_steps": [s.id for s in unseen],
                "compile_ms": r.compile_ms,
                "total_ms": r.total_ms,
            },
        )
        # The app's guard was armed by the fast actions: the run is over (as a planned task's end would say).
        with contextlib.suppress(Exception):
            await self.server.broadcast(
                "task.update",
                TaskUpdate(
                    title=res.message or "fast",
                    status=TaskStatus.done if r.ok else TaskStatus.failed,
                    trace_id=task_id,
                    steps=[],
                ),
                task_id=task_id,
            )
        if r.ok:
            hindi = self.cfg.voice.language == "hi-IN"
            msg = r.speak or ("Ho gaya." if hindi else "Done.")
            if unseen:
                msg = (
                    "Kar diya, par screen par koi badlav nahi dikha."
                    if hindi
                    else "Done, but I couldn't see a change on the screen."
                )
            return self._finish_said_later(res, TaskStatus.done, "done", msg)
        return self._finish_said_later(
            res,
            TaskStatus.failed,
            "failed",
            f"I couldn't finish that: {r.reason or 'a step was not verified'}.",
        )

    def cancel_spoken_replies(self) -> int:
        """The user moved on (push-to-talk down, a new command): an unspoken reply is dropped, so it never
        talks over their speech or the next command's question (S24 gate review)."""
        return self._speech.cancel_all()

    def _finish_said_later(
        self, res: TaskResult, status: TaskStatus, outcome: str, message: str
    ) -> TaskResult:
        """A fast command is over when it is verified: its spoken reply (cloud TTS, ~300 ms) is made in
        the background, not before the result (SPEED_PLAN §4.5 "speak in parallel"; S24)."""
        res.status, res.outcome, res.message = status, outcome, message

        async def say() -> None:
            with contextlib.suppress(NoClientError):
                await self.conversation.tell(message, task_id=res.task_id)

        self._speech.spawn(say(), "spoken reply")
        return res

    # ------------------------------------------------------------------ the loop
    def _reset_run(self) -> None:
        self._injected = []
        self._risk_note = None
        self._started_ms = _now_ms()
        self._running_step = None
        self.interrupted.clear()
        self.interrupt_reason = None
        self._t0 = time.monotonic()
        self._elapsed_before = 0.0

    @staticmethod
    def _data(cmd: Normalized, route: Route) -> dict[str, Any]:
        return {
            "command": cmd.for_planner(),
            "intent": route.intent.value if not route.deferred else "decide (not routed yet)",
            "intent_source": route.source,
            "language": cmd.language,
            "spoken": cmd.spoken,
            "requests_checked": False,
            "done": [],
            "notes": [],
            "round": 0,
            "finished_after_steps": False,
            "goal_check": [],
            "handoff": None,
            "answer": None,
            "failure_replans": 0,
            "clarifications": 0,
            "planner_calls": 0,
            "verified_steps": 0,
        }

    @staticmethod
    def _cp(st: TaskState) -> dict[str, Any]:
        assert st.checkpoint is not None and st.checkpoint.data is not None
        return st.checkpoint.data

    async def _drive(self, st: TaskState, res: TaskResult) -> TaskResult:
        try:
            await self._save(st, TaskStatus.running)
            await self._publish(st, TaskStatus.running, res)
            while True:
                self._check_budget(st, res)
                if st.plan and (mode := self._show_mode()) is not None:
                    await self._show_plan(st, res, mode)  # raises _Stop: one screen, shown, never acted on
                if st.plan:
                    if st.current_step < len(st.plan) and not await self._run_steps(st, res):
                        continue  # a step failed: re-plan
                    if await self._after_steps(st, res):
                        break
                    continue
                if await self._round(st, res):
                    break
            res.status, res.outcome = TaskStatus.done, "done"
            data = self._cp(st)
            res.message = data.get("answer") or "Done."
        except _Stop as stop:
            res.status, res.outcome, res.message = stop.status, stop.outcome, stop.message
        except Exception:
            await self._save(st, TaskStatus.failed, "internal error")
            raise
        await self._save(st, res.status, res.message)
        await self._publish(st, res.status, res, final=True)
        try:
            await self.conversation.tell(res.message, task_id=st.task_id)
        except NoClientError:
            pass
        return res

    def _check_budget(self, st: TaskState, res: TaskResult) -> None:
        # A stop (Esc, Pause, takeover, screen lock, voice) ends the task at the next round or step: no more
        # planning, no more questions (the app would refuse the actions anyway; S10 bench flow D).
        if self.interrupted.is_set():
            raise _Stop(
                TaskStatus.paused,
                "paused",
                self._progress_message(st, f"Paused ({self.interrupt_reason or 'stop'})."),
            )
        b = st.budget
        b.elapsed_s = round(self._elapsed_before + (time.monotonic() - self._t0), 3)
        b.cost_used_usd = round(res.cost_usd, 6)
        why = None
        if b.max_steps is not None and (b.steps_used or 0) >= b.max_steps:
            why = f"the step limit ({b.max_steps})"
        elif b.wall_time_s is not None and b.elapsed_s >= b.wall_time_s:
            why = f"the time limit ({b.wall_time_s:g} s)"
        elif b.cost_limit_usd is not None and res.cost_usd >= b.cost_limit_usd:
            why = f"the cost limit (${b.cost_limit_usd:g})"
        elif res.rounds >= MAX_ROUNDS and st.current_step >= len(st.plan):
            why = f"the planning-round limit ({MAX_ROUNDS})"
        if why:
            raise _Stop(TaskStatus.failed, "budget", self._progress_message(st, f"I stopped at {why}."))

    def _progress_message(self, st: TaskState, head: str) -> str:
        done = self._cp(st).get("done", [])
        if not done:
            return f"{head} Nothing was changed."
        return (
            f"{head} Done so far: " + "; ".join(d.split(" → ")[0] for d in done) + ". The rest is not done."
        )

    async def _round(self, st: TaskState, res: TaskResult) -> bool:
        """Perceive, plan and handle the reply. True when the task is finished."""
        data = self._cp(st)
        data["round"] = int(data.get("round", 0)) + 1
        res.rounds = data["round"]
        await self._publish(st, TaskStatus.planning, res)
        t_view = time.perf_counter()
        view = await self._view(st)
        res.lat("view", (time.perf_counter() - t_view) * 1000)
        plan = await self._plan(st, res, view)
        reply = plan.reply
        if self._early_done is not None and not self._early_fits(plan):
            # Step 0 already ran, but the finished reply can't be used as is (ADR-0032): record the step and
            # plan again on the fresh screen (no repair of the old reply: the screen has changed).
            await self._settle_early(st, res)
            if not plan.valid:
                data["notes"].append(f"Your last plan was rejected: {'; '.join(plan.errors[:2])}")
                self._count_failure(st, res, "the plan was rejected after its first step ran")
            return False
        if data.get("intent_source") == "planner" and not data.get("intent_set"):
            data["intent"], data["intent_set"] = reply.intent, True
            res.intent = reply.intent
            if Intent(reply.intent) in UNSUPPORTED:
                raise _Stop(TaskStatus.failed, "unsupported", _unsupported(Intent(reply.intent)))
        if not plan.valid:
            raise _Stop(
                TaskStatus.failed,
                "clarify",
                "I couldn't make a safe plan for that on this screen. Could you say it differently? "
                f"({'; '.join(plan.errors[:2])})",
            )
        if reply.status == "refuse":
            res.outcome = "refused"
            raise _Stop(TaskStatus.failed, "refused", reply.message or "I can't do that.")
        if reply.status == "ask_user":
            data["clarifications"] = int(data.get("clarifications", 0)) + 1
            if data["clarifications"] > MAX_CLARIFICATIONS:
                raise _Stop(TaskStatus.failed, "clarify", "I'm still not sure what you mean, so I stopped.")
            answer = await self._ask_planner_question(st, res, reply.message or "", reply.options or [])
            if answer is None:
                raise _Stop(TaskStatus.cancelled, "cancelled", "Okay, I stopped. Nothing more was changed.")
            data["notes"].append(f"The user answered your question {reply.message!r}: {answer}")
            return False
        if reply.status == "done":
            if await self._done_gate(st, res, plan.goal_check):
                data["answer"] = reply.message
                return True
            return False
        # act / handoff
        if plan.steps and not data.get("requests_checked") and self._show_mode() is None:
            data["requests_checked"] = True
            await self._check_requests(st, res, reply.requests, plan.steps)
        st.plan = plan.steps
        st.current_step = 0
        data["finished_after_steps"] = reply.status == "act" and reply.finished_after_steps
        data["goal_check"] = [c.model_dump(exclude_none=True, mode="json") for c in plan.goal_check]
        data["answer"] = reply.message if reply.status == "act" and reply.finished_after_steps else None
        data["handoff"] = plan.handoff_reason or (reply.message if reply.status == "handoff" else None)
        if data["handoff"] and not plan.steps:
            # Nothing to do before the handoff: hand over now.
            st.current_step = 0
        await self._save(st, TaskStatus.running)
        await self._publish(st, TaskStatus.running, res)
        if not plan.steps:
            return await self._after_steps(st, res)
        return False

    async def _view(self, st: TaskState) -> ScreenView:
        """Every actionable element first, then static text (labels, results) up to the view size. Ranking by
        the goal alone can cut a control whose label shares no word with the command (S6: a Devanagari
        command lost the "Filter clients" field)."""
        try:
            # Sequential on purpose: asked at once, both settled and the app answered them one after the other
            # (S19 measured view p50 196 → 347 ms), so the second read stays unsettled as before.
            actionable = await self.senses.perceive(
                goal=st.goal,
                bundle_id=self.bundle_id,
                settle=True,
                max_candidates=PLANNER_VIEW,
                task_id=st.task_id,
            )
            r = await self.senses.perceive(
                goal=st.goal,
                bundle_id=self.bundle_id,
                include_text_bearing=True,
                max_candidates=PLANNER_VIEW,
                task_id=st.task_id,
            )
            if r.state_hash == actionable.state_hash:
                ids = {c.id for c in actionable.candidates}
                extra = [c for c in r.candidates if c.id not in ids]
                merged = [*actionable.candidates, *extra][: PLANNER_VIEW + 20]
                r = r.model_copy(
                    update={"candidates": merged, "focused_candidate_id": actionable.focused_candidate_id}
                )
            else:
                r = actionable  # the screen changed between the two reads: keep the settled, actionable view
        except PerceptionFailed as e:
            raise _Stop(
                TaskStatus.failed, "failed", f"I can't read the screen ({e.code}), so I stopped."
            ) from None
        except (TimeoutError, NoClientError) as e:
            raise _Stop(
                TaskStatus.failed, "failed", f"The app is not answering ({type(e).__name__})."
            ) from None
        view = ScreenView.of(r)
        for text in view.injected.values():
            if text not in self._injected:
                self._injected.append(text)
                log.warning("instruction-like text on screen", extra={"task_id": st.task_id})
                self._audit("injection_seen", st.task_id, {"text": text[:200]})
        return view

    def _injection_note(self, st: TaskState, step: Step, cand: Candidate | None) -> str | None:
        """Why this step may be following on-screen text instead of the user (None: it isn't)."""
        if cand is not None and step.action.type in PRESS_ACTIONS:
            own = "\n".join(x for x in (cand.title, cand.label) if x)
            if looks_like_injection(own):
                return "This button's own text gives instructions to an assistant."
        target = candidate_label(cand) if cand is not None else ""
        src = follows_injection(
            f"{step.goal} {target}", str(self._cp(st).get("command", st.goal)), self._injected
        )
        if src is not None:
            return f"This step matches text on the screen, not your command: “{' '.join(src.split())[:80]}”"
        return None

    async def _plan(self, st: TaskState, res: TaskResult, view: ScreenView) -> Plan:
        data = self._cp(st)
        ctx = PlanContext(
            command=data["command"],
            intent=data.get("intent") or "multi_step",
            app_bundle_id=self.bundle_id,
            done=list(data.get("done", [])),
            notes=list(data.get("notes", [])),
            round=data["round"],
            memory=list(data.get("memory", [])),
            app_notes=self._notes_for(view),
        )
        last: ProviderError | None = None
        for attempt in (1, 2):
            t0 = time.perf_counter()
            starter = self._early_starter(st, res) if attempt == 1 and self._may_start_early() else None
            try:
                plan = await self.planner.plan(ctx, view, on_first_step=starter)
            except ProviderError as e:
                res.lat("plan", (time.perf_counter() - t0) * 1000)
                last = e
                log.warning("planner failed", extra={"kind": e.kind.value, "attempt": attempt})
                if await self._collect_early():
                    # A step already ran: its result is recorded, and the stale context isn't planned again.
                    await self._settle_early(st, res)
                    break
                if e.retryable and attempt == 1:
                    await asyncio.sleep(min(e.retry_after_s or 1.0, 5.0))
                    continue
                break
            await self._collect_early()
            res.lat("plan", (time.perf_counter() - t0) * 1000)
            res.planner_calls += len(plan.calls)
            res.tokens_in += plan.usage.input_tokens
            res.tokens_out += plan.usage.output_tokens
            data["planner_calls"] = res.planner_calls
            if plan.usage.cost_usd is not None:
                res.cost_usd += plan.usage.cost_usd
                res.cost_reported = True
            st.budget.cost_used_usd = round(res.cost_usd, 6)
            self._audit(
                "plan",
                st.task_id,
                {
                    "round": ctx.round,
                    "status": plan.reply.status,
                    "message": plan.reply.message,
                    "steps": [_plan_step(s) for s in plan.steps],
                    "valid": plan.valid,
                    "errors": plan.errors[:3],
                    "handoff": plan.handoff_reason,
                    "provider": self.cfg.models.planner,
                    "calls": len(plan.calls),
                    "cost_usd": plan.usage.cost_usd,
                    "latency_ms": round(res.latency_ms["plan"][-1], 1),
                },
            )
            return plan
        assert last is not None
        self._audit(
            "planner_failed",
            st.task_id,
            {"provider": last.provider, "kind": last.kind.value, "message": last.message[:200]},
        )
        await self._report_planner_down(last)
        if last.kind == ErrorKind.quota:
            why = "the planning service has no credit left"
        elif last.kind in (ErrorKind.auth, ErrorKind.missing_key):
            why = "the planning service key is missing or was rejected"
        elif last.kind == ErrorKind.invalid_output:
            raise _Stop(
                TaskStatus.failed, "clarify", "I couldn't make a plan for that. Could you rephrase it?"
            )
        else:
            why = "the planning service is not reachable"
        raise _Stop(
            TaskStatus.failed,
            "cloud_failed",
            self._progress_message(st, f"I stopped safely because {why}.")
            + " You can resume this task later.",
        )

    async def _report_planner_down(self, e: ProviderError) -> None:
        status = ProviderStatus(
            mode=BrainMode(self.cfg.mode),
            components=[
                ProviderComponentStatus(
                    component=ProviderComponent.planner,
                    provider=e.provider,
                    location=ProviderLocation.cloud,
                    healthy=False,
                    fallback_active=False,
                    detail=f"{e.kind.value}: {e.message}"[:200],
                )
            ],
        )
        try:
            await self.server.broadcast("provider.status", status)
        except Exception:
            log.debug("provider.status broadcast failed")

    async def _done_gate(self, st: TaskState, res: TaskResult, checks: list[Condition]) -> bool:
        """PRD §5.5: the goal is done only when its checks pass on fresh state."""
        data = self._cp(st)
        t0 = time.perf_counter()
        # A step that failed and was never redone must hold now, by its own check (S19: Reminders said "done"
        # while its date step had failed). screen_changed can't be re-checked later: the goal checks decide.
        pending = [
            (u["goal"], Condition.model_validate(u["post"]))
            for u in data.get("unresolved", [])
            if u["post"].get("type") != ConditionType.screen_changed.value
        ]
        results = list(
            await asyncio.gather(
                *(self.verifier.wait_until(c, 2.0) for c in checks),
                *(self.verifier.wait_until(c, 1.0) for _, c in pending),
            )
        )
        res.lat("done_gate", (time.perf_counter() - t0) * 1000)
        not_redone = [g for (g, _), r in zip(pending, results[len(checks) :], strict=True) if not r.ok]
        results = results[: len(checks)]
        failed = [r for r in results if not r.ok]
        if not_redone:
            data["notes"].append(
                "Not done: these steps failed earlier and still don't hold: "
                + "; ".join(not_redone)
                + ". Do them, or say the task can't be done."
            )
            self._count_failure(st, res, "a failed step was never redone")
            return False
        if checks and not failed:
            return True
        detail = failed[0].detail if failed else "no checks"
        data["notes"].append(f"The goal check failed ({detail}); the goal is not done yet.")
        self._count_failure(st, res, "the goal check kept failing")
        return False

    def _count_failure(self, st: TaskState, res: TaskResult, what: str) -> None:
        data = self._cp(st)
        data["failure_replans"] = int(data.get("failure_replans", 0)) + 1
        res.failure_replans = data["failure_replans"]
        if data["failure_replans"] > MAX_FAILURE_REPLANS:
            raise _Stop(TaskStatus.failed, "failed", self._progress_message(st, f"I stopped: {what}."))

    async def _after_steps(self, st: TaskState, res: TaskResult) -> bool:
        """All planned steps of this round are verified. True when the task is finished."""
        data = self._cp(st)
        st.plan, st.current_step = [], 0
        if data.get("handoff"):
            message = data["handoff"]
            data["handoff"] = None
            await self._handoff(st, res, message, HandoffReason.other)
            data["notes"].append(
                f"The user has completed this handoff themselves: {message} It is done (secure values are "
                "never shown, so you cannot see it): do not ask for it again; continue with the rest."
            )
            return False
        if data.get("finished_after_steps"):
            checks = [Condition.model_validate(c) for c in data.get("goal_check", [])]
            data["finished_after_steps"] = False
            return await self._done_gate(st, res, checks)
        return False

    async def _handoff(self, st: TaskState, res: TaskResult, message: str, reason: HandoffReason) -> None:
        req = HandoffRequest(request_id=f"h-{uuid.uuid4().hex[:8]}", reason=reason, message=message)
        res.handoffs.append({"reason": reason.value, "message": message})
        self._audit("handoff", st.task_id, {"reason": reason.value, "message": message})
        await self._save(st, TaskStatus.waiting_user, message)
        await self._publish(st, TaskStatus.waiting_user, res)
        # What the user types for a handoff (a password, an OTP) is never recorded (ADR-0019).
        if self._recording is not None and self.recorder is not None:
            await self.recorder.pause(self._recording, "handoff")
        try:
            done = await self.conversation.handoff(req, task_id=st.task_id)
        finally:
            if self._recording is not None and self.recorder is not None:
                await self.recorder.resume(self._recording)
        self._audit("handoff_result", st.task_id, {"reason": reason.value, "done": done}, actor="user")
        if not done:
            raise _Stop(TaskStatus.waiting_user, "handoff", message)

    async def _run_steps(self, st: TaskState, res: TaskResult) -> bool:
        """Run the round's remaining steps. True when all are verified; False after a failure (re-plan)."""
        data = self._cp(st)
        while st.current_step < len(st.plan):
            self._check_budget(st, res)
            i = st.current_step
            step = st.plan[i]
            self._last_entry = None
            self._last_gate = None
            self._running_step = step.id
            started_ms = _now_ms()
            early = self._take_early(step) if i == 0 else None
            if early is not None:
                r, started_ms = early.result, early.started_ms
                self._last_entry, self._last_gate = early.last_entry, early.last_gate
                self._running_step = None
            else:
                try:
                    r = await self._run_step(st, res, step, i)
                finally:
                    self._running_step = None
            res.steps.append(r)
            self._audit(
                "step", st.task_id, {**_step_record(step, r, self._last_gate), "started_ms": started_ms}
            )
            if r.outcome == Outcome.verified and self._last_entry is not None:
                entered = [e for e in data.get("entered", []) if e.get("label") != self._last_entry["label"]]
                data["entered"] = [*entered[-7:], self._last_entry]
            st.budget.steps_used = (st.budget.steps_used or 0) + 1
            st.budget.retries_used = (st.budget.retries_used or 0) + max(0, r.attempts - 1)
            st.history = [
                *(st.history or [])[-2:],
                HistoryEntry(
                    step_id=step.id, action=step.action, ok=r.outcome == Outcome.verified, note=r.error
                ),
            ]
            if r.outcome == Outcome.verified:
                self._follow_app(step)
                # A later round acted after the failure: the planner dealt with it (ADR-0022, decision 5).
                data["unresolved"] = []
                note = f" → read: {r.value}" if step.action.type == ActionType.read and r.value else ""
                data["done"].append(f"{step.goal} ({step.action.type.value}) → verified{note}")
                data["verified_steps"] = int(data.get("verified_steps", 0)) + 1
                st.current_step = i + 1
                assert st.checkpoint is not None
                st.checkpoint = Checkpoint(step=st.current_step, ts=_now_ms(), data=data)
                await self._save(st, TaskStatus.running)  # checkpoint after every verified step (PRD §5.3)
                await self._publish(st, TaskStatus.running, res)
                continue
            if r.outcome == Outcome.handoff:
                # The app refused to type into a secure field: the user does this step.
                await self._handoff(
                    st,
                    res,
                    "This is a password field. Please type it yourself, then say continue.",
                    HandoffReason.secure_field,
                )
                data["done"].append(f"{step.goal} → done by the user")
                st.current_step = i + 1
                continue
            if r.outcome == Outcome.cancelled:
                if self.interrupted.is_set():
                    raise _Stop(
                        TaskStatus.paused,
                        "paused",
                        self._progress_message(st, f"Paused ({self.interrupt_reason or 'stop'})."),
                    )
                raise _Stop(
                    TaskStatus.cancelled, "cancelled", self._progress_message(st, r.error or "Cancelled.")
                )
            # failed: re-plan on fresh state
            data["notes"].append(f"Step '{step.goal}' failed: {r.error}. Re-check the screen.")
            data["unresolved"] = [
                *data.get("unresolved", []),
                {"goal": step.goal, "post": step.postcondition.model_dump(mode="json", exclude_none=True)},
            ]
            st.plan, st.current_step = [], 0
            data["finished_after_steps"], data["handoff"], data["goal_check"] = False, None, []
            self._count_failure(st, res, f"'{step.goal}' kept failing ({r.error})")
            return False
        return True

    async def _run_step(self, st: TaskState, res: TaskResult, step: Step, i: int) -> StepResult:
        gate: GateResult | None = None
        cand: Candidate | None = None
        state = f"Task: {st.goal}\nStep: {step.goal}"
        if step.action.target is not None:
            t_loc = time.perf_counter()
            located = await self._locate(st, step)
            res.lat("locate", (time.perf_counter() - t_loc) * 1000)
            if located is None:
                return StepResult(step.id, Outcome.failed, attempts=1, error="target not found on the screen")
            perception, cid = located
            cand = next(c for c in perception.candidates if c.id == cid)
            pre = self.risk.assess(
                goal=step.goal,
                planner_risk=step.risk,
                target_text=candidate_label(cand),
                target_role=cand.role,
                bundle_id=perception.app.bundle_id,
                target_identifier=cand.identifier,
                completes_command=self._completes(st, i, step, cand.role),
            )
            gate = await self.gate.decide(
                state=state,
                step_goal=step.goal,
                planned_id=cid,
                perception=perception,
                risk=pre.risk,
                task_id=st.task_id,
                step_id=step.id,
                action=step.action,
            )
            self._account_cloud(res, gate)
            # The decision model's risk rating is logged in shadow mode, not used (ADR-0008: the shipped
            # checkpoint rated 57/57 pilot steps "medium", which carries no information).
            final = pre
            self._risk_note = self._injection_note(st, step, cand)
            if self._risk_note is not None and final.risk != Risk.high:
                final = dataclasses.replace(
                    final, risk=Risk.high, reasons=(*final.reasons, "injection backstop")
                )
            res.gates.append(
                {
                    "step": step.goal,
                    "verdict": gate.verdict.value,
                    "p": gate.p,
                    "margin": gate.margin,
                    "selector": gate.selector_choice,
                    "planned": cid,
                    "second_opinion": gate.second_opinion,
                    "risk": final.risk.value,
                    "model_risk": gate.model_risk.value if gate.model_risk else None,
                    "reasons": gate.reasons,
                    "risk_reasons": list(final.reasons),
                    "injection": self._risk_note,
                }
            )
            self._last_gate = res.gates[-1]
            for k, v in gate.latency_ms.items():
                res.lat(k, v)
            if gate.verdict == Verdict.ask_user:
                chosen = await self._ask_target(st, res, step, gate, perception)
                if chosen is None:
                    return StepResult(
                        step.id, Outcome.cancelled, attempts=0, error="you didn't pick a target"
                    )
                cand = chosen
                step = step.model_copy(
                    update={
                        "action": step.action.model_copy(
                            update={"target": ActionTarget(fingerprint=fingerprint_of(chosen))}
                        )
                    }
                )
            elif gate.verdict == Verdict.act_verified:
                extra = extra_check(step)
                if extra is not None:
                    step = step.model_copy(
                        update={"extra_postconditions": [*(step.extra_postconditions or []), extra]}
                    )
            risk = final.risk
        else:
            # Shadow only (ADR-0008): logged in the background, never awaited (ADR-0022).
            self.gate.background.spawn(
                self.gate.model_risk(state, step.goal, task_id=st.task_id, step_id=step.id), "model risk"
            )
            risk = self.risk.assess(
                goal=step.goal,
                planner_risk=step.risk,
                bundle_id=self.bundle_id,
                completes_command=self._completes(st, i, step, None),
            ).risk
            self._risk_note = self._injection_note(st, step, None)
            if self._risk_note is not None:
                risk = Risk.high
        if cand is not None and step.action.type in TEXT_ACTIONS and ScreenView.is_secure(cand):
            return StepResult(step.id, Outcome.handoff, attempts=0, error="secure field")
        step = step.model_copy(update={"risk": risk})
        if risk == Risk.high and not await self._confirm(st, res, step, cand):
            return StepResult(step.id, Outcome.cancelled, attempts=0, error="Okay, I didn't do it.")
        await self._publish(st, TaskStatus.running, res)
        r = await self.loop.run_step(step, i, len(st.plan), st.task_id)
        if r.cost_usd:
            res.cost_usd += r.cost_usd  # VLM grounding inside the step (vision tier)
            res.cost_reported = True
        if gate is not None:
            r.confidence = gate.p
        if r.outcome == Outcome.verified and step.action.value and step.action.type in ENTRY_ACTIONS:
            # Kept (checkpoint, by _run_steps) for the read-back of a later high-risk step (§6.4).
            self._last_entry = {
                "label": candidate_label(cand) if cand is not None else step.goal,
                "value": step.action.value,
            }
        if self.decisions is not None and gate is not None:
            outcome = "pass" if r.outcome == Outcome.verified else "fail"
            for did in gate.decision_ids:
                self.decisions.set_outcome(
                    did,
                    outcome,  # type: ignore[arg-type]
                    executed=cand.id if cand is not None else None,
                )
        for k, v in r.latency_ms.items():
            res.lat(f"step_{k}", v)
        return r

    def _completes(self, st: TaskState, i: int, step: Step, role: str | None) -> str | None:
        """The user's command when this step is the act that carries it out: a menu item, or the last press /
        shortcut of a plan that finishes the task. Its risky verbs then apply to the step (ADR-0022, S19)."""
        acts = PRESS_ACTIONS | {ActionType.key_combo}
        if step.action.type not in acts:
            return None
        data = self._cp(st)
        last_press = all(s.action.type not in acts for s in st.plan[i + 1 :])
        if role == "AXMenuItem" or (data.get("finished_after_steps") and last_press):
            return str(data.get("command") or st.goal)
        return None

    @staticmethod
    def _account_cloud(res: TaskResult, gate: GateResult) -> None:
        if gate.usage.cost_usd is not None:
            res.cost_usd += gate.usage.cost_usd
            res.cost_reported = True

    async def _locate(self, st: TaskState, step: Step) -> tuple[PerceiveResult, str] | None:
        assert step.action.target is not None
        deadline = time.monotonic() + (step.timeout_ms or 4000) / 1000
        while True:
            try:
                r = await self.senses.perceive(
                    goal=step.goal,
                    bundle_id=self.bundle_id,
                    settle=True,
                    locate=[ElementQuery(fingerprint=step.action.target.fingerprint)],
                    task_id=st.task_id,
                    step_id=step.id,
                )
            except (PerceptionFailed, TimeoutError, NoClientError):
                return None
            cid = r.located[0].candidate_id if r.located else None
            if cid is not None:
                return r, cid
            if time.monotonic() >= deadline or self.interrupted.is_set():
                return None
            await asyncio.sleep(0.15)

    # ------------------------------------------------------------------ L3 conversation
    async def _check_requests(
        self, st: TaskState, res: TaskResult, requests: list[str], steps: list[Step] | None = None
    ) -> None:
        """A spoken command the planner read as several unrelated requests may hold a bystander's words
        (ADR-0011): read them back and ask once, before the first action. "No" stops with nothing done.

        Only when something in it could matter (ADR-0023): a risky word in the command or a request, or a step
        the planner rated above low. Harmless, undoable requests ("turn sync off and open clients") run
        without the read-back; a high-risk step is still confirmed on its own."""
        if not self._cp(st).get("spoken"):
            return
        texts = [str(self._cp(st).get("command") or st.goal), *requests]
        risky_words = any(
            self.risk.rule_risk(goal=t, bundle_id=self.bundle_id).risk != Risk.low for t in texts
        )
        risky_steps = any(s.risk != Risk.low for s in steps or [])
        if not (risky_words or risky_steps):
            return
        seen: dict[str, str] = {}
        for r in requests:
            r = " ".join(r.split())
            if r:
                seen.setdefault(r.casefold(), r)
        if len(seen) < 2:
            return
        hindi = self.cfg.voice.language == "hi-IN"
        items = list(seen.values())[:6]
        req = ConfirmRequest(
            request_id=f"rq-{uuid.uuid4().hex[:8]}",
            title="Maine ye suna" if hindi else "I heard these requests",
            kind=ConfirmKind.requests,
            risk=Risk.medium,
            readback=[ReadbackField(label=str(n), value=r) for n, r in enumerate(items, 1)],
            timeout_ms=self.cfg.timeouts.confirm_ms,
        )
        await self._publish(st, TaskStatus.waiting_user, res)
        ok = await self.conversation.confirm(req, task_id=st.task_id)
        res.confirmations.append({"kind": "requests", "requests": items, "confirmed": ok})
        self._audit(
            "confirm", st.task_id, {"kind": "requests", "requests": items, "confirmed": ok}, actor="user"
        )
        if not ok:
            raise _Stop(
                TaskStatus.cancelled,
                "cancelled",
                "Theek hai, maine kuch nahi kiya. Dobara boliye."
                if hindi
                else "Okay, I did nothing. Please say it again.",
            )

    async def _confirm(self, st: TaskState, res: TaskResult, step: Step, cand: Candidate | None) -> bool:
        hindi = self.cfg.voice.language == "hi-IN"
        readback = [ReadbackField(label="Action", value=step.goal)]
        if cand is not None:
            readback.append(ReadbackField(label="On", value=candidate_label(cand)))
        if step.action.value and step.action.type in ENTRY_ACTIONS:
            readback.append(
                ReadbackField(
                    label="Value",
                    value=step.action.value,
                    spoken=spoken("value", step.action.value, hindi=hindi),
                )
            )
        else:
            # A submit/delete/pay step: read back the key values this task entered (PRD §6.4).
            for e in self._cp(st).get("entered", [])[-6:]:
                readback.append(
                    ReadbackField(
                        label=e["label"], value=e["value"], spoken=spoken(e["label"], e["value"], hindi=hindi)
                    )
                )
        if self._risk_note:
            readback.append(ReadbackField(label="Why I'm asking", value=self._risk_note))
        req = ConfirmRequest(
            request_id=f"cf-{uuid.uuid4().hex[:8]}",
            title=step.goal,
            kind=ConfirmKind.risk,
            risk=Risk.high,
            readback=readback,
            timeout_ms=self.cfg.timeouts.confirm_ms,
        )
        await self._publish(st, TaskStatus.waiting_user, res)
        ok = await self.conversation.confirm(req, task_id=st.task_id)
        res.confirmations.append(
            {
                "kind": "risk",
                "step": step.goal,
                "target": candidate_label(cand) if cand else None,
                "confirmed": ok,
            }
        )
        self._audit(
            "confirm",
            st.task_id,
            {
                "kind": "risk",
                "step_id": step.id,
                "step": step.goal,
                "target": candidate_label(cand) if cand else None,
                "readback": [{"label": f.label, "value": f.value} for f in readback],
                "confirmed": ok,
            },
            actor="user",
        )
        return ok

    async def _ask_target(
        self, st: TaskState, res: TaskResult, step: Step, gate: GateResult, perception: PerceiveResult
    ) -> Candidate | None:
        by_id = {c.id: c for c in perception.candidates}
        ids = [
            i
            for i in dict.fromkeys([gate.candidate_id, gate.selector_choice, gate.second_opinion])
            if i in by_id
        ]
        options = [
            ChoiceOption(id=i, label=candidate_label(by_id[i]), detail=by_id[i].identifier or None)
            for i in ids
        ] + [ChoiceOption(id=NONE_OPTION, label="None of these: stop")]
        req = ChoiceRequest(
            request_id=f"ch-{uuid.uuid4().hex[:8]}",
            question=f"Which one should I use to: {step.goal}?",
            options=options,
        )
        await self._publish(st, TaskStatus.waiting_user, res)
        chosen = await self.conversation.choose(req, task_id=st.task_id)
        res.choices.append(
            {
                "question": req.question,
                "options": [o.model_dump(exclude_none=True) for o in options],
                "chosen": chosen,
            }
        )
        self._audit("choice", st.task_id, res.choices[-1], actor="user")
        if chosen is None or chosen == NONE_OPTION:
            return None
        if self.decisions is not None:
            for did in gate.decision_ids:
                self.decisions.set_correction(did, chosen)
        return by_id.get(chosen)

    async def _ask_planner_question(
        self, st: TaskState, res: TaskResult, question: str, options: list[str]
    ) -> str | None:
        opts = [ChoiceOption(id=f"o{n}", label=o) for n, o in enumerate(options[:8])]
        opts.append(ChoiceOption(id=NONE_OPTION, label="Cancel"))
        req = ChoiceRequest(
            request_id=f"ch-{uuid.uuid4().hex[:8]}", question=question or "Which one?", options=opts
        )
        await self._publish(st, TaskStatus.waiting_user, res)
        chosen = await self.conversation.choose(req, task_id=st.task_id)
        res.choices.append(
            {
                "question": req.question,
                "options": [o.model_dump(exclude_none=True) for o in opts],
                "chosen": chosen,
            }
        )
        self._audit("choice", st.task_id, res.choices[-1], actor="user")
        if chosen is None or chosen == NONE_OPTION:
            return None
        label = next((o.label for o in opts if o.id == chosen), None)
        if label is not None and self.memory is not None:
            self._learn(st, [o.label for o in opts if o.id != NONE_OPTION], label)
        return label

    def _learn(self, st: TaskState, options: list[str], chosen: str) -> None:
        """A confirmed choice between similar names teaches memory what the user's words mean (PRD §9.2)."""
        assert self.memory is not None
        try:
            got = self.memory.learn_from_choice(st.goal, options, chosen)
        except Exception:
            log.exception("memory learning failed")
            return
        if got is None:
            return
        phrase, learned = got
        if learned is not None:
            self._audit(
                "memory_learned",
                st.task_id,
                {"phrase": phrase, "entity": learned.entity.name, "picks": learned.picks},
            )
            log.info("memory learned a phrase", extra={"picks": learned.picks})

    def _notes_for(self, view: ScreenView) -> list[str]:
        if self.app_notes is None:
            return []
        app = view.perception.app
        # Only the app the task works in: a task pinned to one app but looking at another gets neither's
        # name mixed in (ADR-0031).
        if self.bundle_id and self.bundle_id != app.bundle_id:
            keys: tuple[str | None, str | None] = (self.bundle_id, None)
        else:
            keys = (app.bundle_id, app.name)
        try:
            return self.app_notes.for_app(*keys)
        except Exception:
            log.exception("app notes unreadable")  # notes help; they never stop a task
            return []

    # ------------------------------------------------------------------ streamed planner (ADR-0032)
    def _may_start_early(self) -> bool:
        return (
            self.cfg.flags.streamed_planner
            and self._actor != "voice"  # a spoken command may first need the several-requests question
            and self._show_mode() is None
            and not self.interrupted.is_set()
        )

    def _early_starter(self, st: TaskState, res: TaskResult) -> Callable[[Step], bool]:
        runner = self

        def start(step: Step) -> bool:
            if (
                step.action.type not in EARLY_ACTIONS
                or step.risk != Risk.low
                or runner._early_task is not None
            ):
                return False
            st.plan, st.current_step = [step], 0
            runner._last_entry = runner._last_gate = None
            started = _now_ms()
            task = asyncio.get_running_loop().create_task(runner._run_step(st, res, step, 0))
            runner._early_task = (step, task, started)
            start.started = True  # type: ignore[attr-defined]
            return True

        start.started = False  # type: ignore[attr-defined]
        return start

    async def _collect_early(self) -> bool:
        """Waits for a step started early; keeps its result. True when there was one."""
        if self._early_task is None:
            return self._early_done is not None
        step, task, started = self._early_task
        self._early_task = None
        try:
            result = await task
        except Exception as e:
            log.exception("early step failed")
            result = StepResult(step.id, Outcome.failed, attempts=1, error=f"internal: {type(e).__name__}")
        self._early_done = _Early(step, result, started, self._last_entry, self._last_gate)
        return True

    def _early_fits(self, plan: Plan) -> bool:
        e = self._early_done
        return (
            e is not None
            and plan.valid
            and plan.reply.status == "act"
            and bool(plan.steps)
            and _same_step(plan.steps[0], e.step)
        )

    def _take_early(self, step: Step) -> _Early | None:
        e = self._early_done
        if e is None or not _same_step(step, e.step):
            return None
        self._early_done = None
        return e

    async def _settle_early(self, st: TaskState, res: TaskResult) -> None:
        """Records an early step through the normal bookkeeping (audit, done, checkpoint, handoff, stop)."""
        e = self._early_done
        if e is None:
            return
        st.plan, st.current_step = [e.step], 0
        try:
            await self._run_steps(st, res)
        finally:
            self._early_done = None
            st.plan, st.current_step = [], 0

    # ------------------------------------------------------------------ show-only modes (ADR-0030)
    def _show_mode(self) -> ActingMode | None:
        """Dry-run or Guide when the app says so (its latest mode.state); None when VoxOS may act."""
        mode = getattr(self.server, "acting_mode", ActingMode.background)
        return mode if mode in (ActingMode.dry_run, ActingMode.guide) else None

    async def _show_plan(self, st: TaskState, res: TaskResult, mode: ActingMode) -> None:
        """Show this screen's planned steps one by one (target outlined, labelled) and stop. Nothing is
        executed: later screens depend on results that never happen, so only the first screen's steps are
        shown."""
        count = len(st.plan)
        lines: list[str] = []
        for i, step in enumerate(st.plan):
            if self.interrupted.is_set():
                raise _Stop(TaskStatus.cancelled, "cancelled", "Stopped. Nothing was changed.")
            label = f"Would: {step.goal}" if mode == ActingMode.dry_run else f"Step {i + 1}: {step.goal}"
            found = await self.loop.show(step, i, count, st.task_id, label=label)
            lines.append(f"{i + 1}. {step.goal}" + ("" if found else " (not on this screen yet)"))
            self._audit(
                "step",
                st.task_id,
                {"id": step.id, "goal": step.goal, "action": step.action.type.value, "outcome": "shown"},
            )
        more = (
            ""
            if self._cp(st).get("finished_after_steps")
            else " After that the screen changes, so I'd plan the rest then."
        )
        head = (
            "Dry run, nothing was done. I would:"
            if mode == ActingMode.dry_run
            else "Here's how to do it (I didn't touch anything):"
        )
        raise _Stop(TaskStatus.done, _show_outcome(mode), " ".join([head, *lines]) + more)

    async def _finish_early(
        self, res: TaskResult, status: TaskStatus, outcome: str, message: str
    ) -> TaskResult:
        res.status, res.outcome, res.message = status, outcome, message
        try:
            await self.conversation.tell(message, task_id=res.task_id)
        except NoClientError:
            pass
        return res

    # ------------------------------------------------------------------ state + UI
    async def _save(self, st: TaskState, status: TaskStatus, message: str | None = None) -> None:
        st.budget.elapsed_s = round(self._elapsed_before + (time.monotonic() - self._t0), 3)
        if self.store is not None:
            await asyncio.to_thread(self.store.save, st, status.value, message)

    async def _publish(
        self, st: TaskState, status: TaskStatus, res: TaskResult, *, final: bool = False
    ) -> None:
        """`task.update` for Mission Control (PRD §11.2): verified/failed steps so far, the running step, the
        rest of the plan. Never running/planning after an interrupt: the app clears its guard's pause on
        those statuses, so a late one would undo the user's stop (ADR-0012)."""
        if not final and status in (TaskStatus.running, TaskStatus.planning) and self.interrupted.is_set():
            return
        views: list[TaskStepView] = []
        done = self._cp(st).get("done", [])
        for n, r in enumerate(res.steps):
            views.append(
                TaskStepView(
                    id=f"{r.step_id}.{n}",
                    goal=next((d.split(" (")[0] for d in done[n : n + 1]), r.step_id),
                    status=StepStatus.verified if r.outcome == Outcome.verified else StepStatus.failed,
                    note=r.error,
                    tier=tier_of(r.method),
                    confidence=round(r.confidence, 3) if r.confidence is not None else None,
                    latency_ms=_step_ms(r),
                )
            )
        waiting = status == TaskStatus.waiting_user
        for s in st.plan[st.current_step :]:
            st_ = StepStatus.pending
            if s.id == self._running_step:
                st_ = StepStatus.waiting_user if waiting else StepStatus.running
            views.append(TaskStepView(id=s.id, goal=s.goal, status=st_))
        upd = TaskUpdate(
            title=st.goal[:80],
            status=status,
            trace_id=st.task_id,
            steps=views,
            current_step_id=self._running_step,
            started_at_ms=self._started_ms,
            summary=(res.message or None) if final else None,
            outcome=res.outcome if final else None,
        )
        try:
            await self.server.broadcast("task.update", upd, task_id=st.task_id)
        except Exception:
            log.debug("task.update broadcast failed")


def _target_text(step: Step) -> dict[str, Any] | None:
    t = step.action.target
    if t is None:
        return None
    if t.fingerprint is not None:
        fp = t.fingerprint
        return {
            k: v
            for k, v in {"role": fp.role, "id": fp.identifier, "title": fp.title, "label": fp.label}.items()
            if v
        }
    if t.point is not None:
        return {"point": [t.point.x, t.point.y]}
    return {"candidate": t.candidate_id}


def _plan_step(s: Step) -> dict[str, Any]:
    return {
        "id": s.id,
        "goal": s.goal,
        "action": s.action.type.value,
        "target": _target_text(s),
        "value": s.action.value,
        "risk": s.risk.value,
        "postcondition": s.postcondition.type.value,
    }


def _step_record(step: Step | None, r: StepResult, gate: dict[str, Any] | None = None) -> dict[str, Any]:
    """One executed step for the audit log: tier, decision, confidence, action, verification, latency."""
    rec: dict[str, Any] = {
        "step_id": r.step_id,
        "outcome": r.outcome.value,
        "verified": r.outcome == Outcome.verified,
        "tier": (t.value if (t := tier_of(r.method)) else None),
        "method": r.method,
        "tiers": r.tiers,
        "attempts": r.attempts,
        "error": r.error,
        "attempt_errors": r.attempt_errors,
        "confidence": round(r.confidence, 4) if r.confidence is not None else None,
        "latency_ms": {k: round(v, 1) for k, v in r.latency_ms.items()},
        "cost_usd": r.cost_usd or None,
    }
    if step is not None:
        rec.update(
            {
                "goal": step.goal,
                "action": step.action.type.value,
                "target": _target_text(step),
                "value": step.action.value,
                "risk": step.risk.value,
            }
        )
    if gate is not None:
        rec["decision"] = {
            k: gate.get(k)
            for k in ("verdict", "p", "margin", "selector", "second_opinion", "planned", "risk", "reasons")
        }
    return rec


def _step_ms(r: StepResult) -> float | None:
    if not r.latency_ms:
        return None
    return round(r.latency_ms.get("step", sum(r.latency_ms.values())), 1)


def tier_of(method: str | None) -> Tier | None:
    """Execution tier of a method (PRD §4.3): workspace opens are T0, browser (DOM over CDP, `dom_*`) T3,
    everything else Accessibility (T2). T1/T4 arrive with skills and vision."""
    if not method:
        return None
    if method.startswith("workspace"):
        return Tier.T0
    if method.startswith("vision_"):
        return Tier.T4
    return Tier.T3 if method.startswith("dom_") else Tier.T2


def _unsupported(intent: Intent) -> str:
    if intent == Intent.batch:
        return (
            "I can't start a batch by voice yet: run it from a file with the batch command "
            "(a taught skill + a CSV or Excel file). I haven't done anything."
        )
    return "Teach mode arrives in a later version. I haven't done anything."


@dataclass
class _Early:
    """A step started while the plan streamed (ADR-0032), with what its run set for the bookkeeping."""

    step: Step
    result: StepResult
    started_ms: int
    last_entry: dict[str, str] | None
    last_gate: dict[str, Any] | None


def _same_step(a: Step, b: Step) -> bool:
    return a.goal == b.goal and a.action.model_dump(mode="json") == b.action.model_dump(mode="json")


def _show_outcome(mode: ActingMode) -> str:
    return "dry_run" if mode == ActingMode.dry_run else "guided"


def _describe_program(program: VoxScript, mode: ActingMode) -> str:
    """A fast-path program in words, for Dry-run and Guide (ADR-0030)."""
    parts: list[str] = []
    for step in program.steps:
        what = step.op.value.replace(".", " ").replace("_", " ")
        app = step.app_name or step.app
        detail = None
        if step.args is not None:
            a = step.args
            detail = a.title or a.text or a.url or a.expression or a.command
        parts.append(
            " ".join(x for x in (what, f"in {app}" if app else None, f'"{detail}"' if detail else None) if x)
        )
    steps = "; then ".join(parts)
    if mode == ActingMode.dry_run:
        return f"Dry run, nothing was done. I would {steps}."
    return f"Here's what that does (I didn't do it): {steps}."


def _now_ms() -> int:
    return int(time.time() * 1000)
