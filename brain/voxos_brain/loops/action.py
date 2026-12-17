"""L1 action loop, deterministic part (PRD §5.1): perceive → locate → preview → act → settle → verify.

Used by scripted plans (Phase 1 gate) and, from Phase 2, as the executor under the planner and the gates.
No model calls here: the target comes from the step's fingerprint, re-located by the app.

Every side-effecting action is preceded by `act.preview` and the preview time (the app refuses
otherwise), carries the state hash it was decided on, and is verified by the step's postcondition(s)
on fresh, settled state.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain import vision
from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.senses import Senses
from voxos_brain.brain.verifier import Check, Verifier
from voxos_brain.brain.vision import VisionTools
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer, NoClientError
from voxos_brain.providers.errors import ProviderError
from voxos_brain.schemas import Step
from voxos_brain.schemas.generated.common import (
    ActionTarget,
    ActionType,
    Condition,
    ConditionType,
    ElementQuery,
    Fingerprint,
    Point,
    Rect,
    Tier,
)
from voxos_brain.schemas.generated.ipc.act_execute import ActExecute
from voxos_brain.schemas.generated.ipc.act_preview import ActPreview
from voxos_brain.schemas.generated.ipc.act_result import ActErrorCode, ActResult
from voxos_brain.schemas.generated.ipc.error import ErrorMessage
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffReason, HandoffRequest
from voxos_brain.schemas.generated.ipc.task_update import StepStatus, TaskStatus, TaskStepView, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_interrupt import UserInterrupt

log = logging.getLogger("voxos.loop.action")

T0_ACTIONS = {
    ActionType.open,
    ActionType.applescript,
    ActionType.quit_app,
    ActionType.close_window,
    ActionType.minimize_window,
}
NO_SIDE_EFFECT = {ActionType.read, ActionType.wait_for}
RETRYABLE = {ActErrorCode.stale_state, ActErrorCode.not_found, ActErrorCode.failed, ActErrorCode.timeout}
# Actions the vision tier can do at a point (ADR-0015).
VISION_ACTIONS = {
    ActionType.click,
    ActionType.double_click,
    ActionType.right_click,
    ActionType.focus,
    ActionType.set_value,
    ActionType.type_text,
    ActionType.key_combo,
}
TEXT_ENTRY_ACTIONS = {ActionType.set_value, ActionType.type_text, ActionType.key_combo}
# With no AX to say "secure field", a field named like this is the user's to type (PRD §4.4).
SECRET_LABEL = re.compile(r"pass(word|code)|\bpin\b|\botp\b|one.time|cvv|पासवर्ड|ओटीपी", re.IGNORECASE)
# The VLM's own confidence below which its point is not used.
VLM_MIN_CONFIDENCE = 0.6


def timeout_s_of(step: Step) -> float:
    return (step.timeout_ms or 4000) / 1000


class Outcome(StrEnum):
    verified = "verified"
    failed = "failed"
    handoff = "handoff"  # a secure field (or other handoff): the user must do this step
    cancelled = "cancelled"  # kill switch, takeover, screen lock


@dataclass
class StepResult:
    step_id: str
    outcome: Outcome
    attempts: int = 0
    first_try_ok: bool = False
    error: str | None = None
    method: str | None = None
    value: str | None = None
    latency_ms: dict[str, float] = field(default_factory=dict)
    # Why each failed attempt failed, in order (the last one is also in `error`).
    attempt_errors: list[str] = field(default_factory=list)
    # The state hash the last attempt acted on (baseline for screen_changed).
    baseline_hash: str | None = None
    # The decision gate's confidence in the target (Mission Control), when a gate ran.
    confidence: float | None = None
    # Every tier this step tried, in order (PRD §4.3 escalation; the audit checks none was skipped).
    tiers: list[dict[str, object]] = field(default_factory=list)
    # How the vision tier found the target: "ocr" or "vlm" (None on other tiers).
    value_source: str | None = None
    # Cloud cost spent inside the step (VLM grounding).
    cost_usd: float = 0.0
    # The app's base tier was looked at once instead of waited on (per-app tier preference).
    quick_base: bool = False


@dataclass
class RunResult:
    status: TaskStatus
    steps: list[StepResult]
    interrupt: str | None = None

    @property
    def handoff(self) -> bool:
        return any(s.outcome == Outcome.handoff for s in self.steps)


def _target_query(target: ActionTarget) -> ElementQuery:
    return ElementQuery(fingerprint=target.fingerprint or Fingerprint())


class ActionLoop:
    def __init__(
        self,
        server: BrainServer,
        *,
        bundle_id: str | None = None,
        preview_ms: int = 250,
        interrupted: asyncio.Event | None = None,
        announce_handoff: bool = True,
        retry_unverified: bool = True,
        senses: Senses | None = None,
        tier_retries: int = 2,
        record_tier: Tier | None = None,
        allow_escalation: bool = True,
    ) -> None:
        self.server = server
        self.senses = senses or Senses(server)
        self.bundle_id = bundle_id
        self.preview_ms = preview_ms
        self.verifier = Verifier(server, bundle_id, senses=self.senses)
        self.interrupted = interrupted or asyncio.Event()
        # False when the caller (the task loop) runs the handoff conversation itself.
        self.announce_handoff = announce_handoff
        # False: an action the app performed but whose postcondition failed is not repeated (a second click
        # on a toggle undoes the first); the step fails and the planner re-plans on fresh state (ADR-0008).
        self.retry_unverified = retry_unverified
        # PRD §4.3: at most this many retries per tier when escalating.
        self.tier_retries = tier_retries
        # Skill replay (T1, ADR-0016): actions still run on the app's tier, but the tier record says T1, and
        # escalation out of T1 is self-healing's job (S14), so it is off for replays until then.
        self.record_tier = record_tier
        self.allow_escalation = allow_escalation

    async def run_step(
        self, step: Step, index: int = 0, count: int = 1, task_id: str | None = None
    ) -> StepResult:
        res = StepResult(step.id, Outcome.failed)
        res.quick_base = self._quick_base(step)
        try:
            return await self._run_step(step, index, count, task_id, res)
        finally:
            mem = self.senses.tier_memory
            if mem is not None and self.bundle_id is not None and res.tiers:
                mem.record(self.bundle_id, res.tiers)

    def _quick_base(self, step: Step) -> bool:
        mem = self.senses.tier_memory
        return (
            mem is not None
            and self.bundle_id is not None
            and step.action.target is not None
            and self._vision_on()
            and mem.quick_base(self.bundle_id)
        )

    def _vision_on(self) -> bool:
        v = self.senses.vision
        return v is not None and v.enabled

    async def _run_step(
        self, step: Step, index: int, count: int, task_id: str | None, res: StepResult
    ) -> StepResult:
        timeout_s = (step.timeout_ms or 4000) / 1000
        attempts = 1 + (step.max_retries if step.max_retries is not None else 2)
        t_step = time.perf_counter()
        for attempt in range(attempts):
            res.attempts = attempt + 1
            if self.interrupted.is_set():
                res.outcome, res.error = Outcome.cancelled, "interrupted"
                if attempt:
                    self._note_tier(res, step, attempt)
                return res
            if step.precondition is not None:
                pre = await self.verifier.wait_until(step.precondition, timeout_s)
                if not pre.ok:
                    res.error = f"precondition not met: {pre.detail}"
                    res.attempt_errors.append(res.error)
                    continue
            ok, done = await self._attempt(step, index, count, task_id, res)
            if not ok and res.error:
                res.attempt_errors.append(res.error)
            if done:
                self._note_tier(res, step, res.attempts)
                return res
            if not ok and res.error == "target not found" and self._can_escalate(step, res):
                break  # the locate already waited the whole step timeout: no data on this tier
            if not ok and res.method is None and res.error and res.error.startswith("failed:"):
                # The app reported a failure, but some actions take effect anyway (e.g. a button whose window
                # closes mid-press). Check before retrying, so nothing is done twice.
                if all(
                    c.ok for c in [await self.verifier.check(step.postcondition, baseline=res.baseline_hash)]
                ):
                    ok = True
            if ok:
                t0 = time.perf_counter()
                checks = await self._verify(step, timeout_s, res.baseline_hash)
                res.latency_ms["verify"] = (time.perf_counter() - t0) * 1000
                failed = [c for c in checks if not c.ok]
                if not failed:
                    res.outcome, res.error = Outcome.verified, None
                    res.first_try_ok = attempt == 0
                    res.latency_ms["step"] = (time.perf_counter() - t_step) * 1000
                    self._note_tier(res, step, res.attempts)
                    return res
                res.error = f"postcondition failed: {failed[0].detail}"
                res.attempt_errors.append(res.error)
                if not self.retry_unverified:
                    break
        self._note_tier(res, step, res.attempts)
        if self._can_escalate(step, res):
            await self._run_vision(step, index, count, task_id, res)
        elif step.on_fail.value == "escalate_tier" and res.outcome == Outcome.failed:
            res.error = f"{res.error} ({self._why_no_escalation(step, res)})"
        res.latency_ms["step"] = (time.perf_counter() - t_step) * 1000
        return res

    # ---------------------------------------------------------------- tiers (PRD §4.3)

    def base_tier(self, step: Step) -> Tier:
        return self.senses.tier(self.bundle_id) or (Tier.T0 if step.action.type in T0_ACTIONS else Tier.T2)

    def _note_tier(self, res: StepResult, step: Step, attempts: int) -> None:
        entry: dict[str, object] = {
            "tier": (self.record_tier or self.base_tier(step)).value,
            "attempts": attempts,
            "result": res.outcome.value if res.outcome != Outcome.failed else (res.error or "failed"),
        }
        if self.record_tier is not None:
            entry["via"] = self.base_tier(step).value
        if res.quick_base:
            entry["quick"] = True
        res.tiers.append(entry)

    def _why_no_escalation(self, step: Step, res: StepResult) -> str:
        if not self.allow_escalation:
            return "skill replay: no escalation until self-healing"
        v = self.senses.vision
        if v is None or not v.enabled:
            return "no higher tier: the vision tier is off"
        if res.method is not None:
            return "not escalated: the action was performed, so another tier could do it twice"
        if step.action.target is None or step.action.type not in VISION_ACTIONS:
            return "no higher tier for this action"
        return "no higher tier"

    def _can_escalate(self, step: Step, res: StepResult) -> bool:
        v = self.senses.vision
        return (
            self.allow_escalation
            and step.on_fail.value == "escalate_tier"
            and v is not None
            and v.enabled
            and self.bundle_id is not None
            and step.action.target is not None
            and step.action.type in VISION_ACTIONS
            and res.outcome == Outcome.failed
            and res.method is None  # never performed on the lower tier: nothing is done twice
            and not self.interrupted.is_set()
        )

    async def _run_vision(
        self, step: Step, index: int, count: int, task_id: str | None, res: StepResult
    ) -> None:
        """T4: find the target on a screenshot (OCR, then the VLM), act at the point, verify. At most
        `tier_retries` retries. Updates `res` in place."""
        v = self.senses.vision
        assert v is not None and self.bundle_id is not None
        tries = 0
        for attempt in range(1 + self.tier_retries):
            tries = attempt + 1
            res.attempts += 1
            if self.interrupted.is_set():
                res.outcome, res.error = Outcome.cancelled, "interrupted"
                break
            ok, done = await self._attempt_vision(step, index, count, task_id, res, v)
            if not ok and res.error:
                res.attempt_errors.append(res.error)
            if done:
                break
            if ok:
                checks = await self._verify(step, timeout_s_of(step), res.baseline_hash)
                failed = [c for c in checks if not c.ok]
                if not failed:
                    res.outcome, res.error = Outcome.verified, None
                    break
                res.error = f"postcondition failed: {failed[0].detail}"
                res.attempt_errors.append(res.error)
                if not self.retry_unverified:
                    break
            await asyncio.sleep(0.3)
        res.tiers.append(
            {
                "tier": Tier.T4.value,
                "attempts": tries,
                "result": res.outcome.value if res.outcome != Outcome.failed else (res.error or "failed"),
                "via": res.value_source,
            }
        )

    async def _attempt_vision(
        self, step: Step, index: int, count: int, task_id: str | None, res: StepResult, v: VisionTools
    ) -> tuple[bool, bool]:
        action = step.action
        assert action.target is not None and self.bundle_id is not None
        fp = action.target.fingerprint
        texts = vision.wanted_texts(fp)
        if action.type in TEXT_ENTRY_ACTIONS and any(SECRET_LABEL.search(t) for t in [*texts, step.goal]):
            # No AX on this screen to tell a secure field: a field named like a password is the user's.
            res.outcome, res.error = Outcome.handoff, "vision tier: a password/OTP field is typed by the user"
            return False, True
        t0 = time.perf_counter()
        try:
            shot = await vision.capture(
                self.server,
                self.bundle_id,
                languages=vision.languages_for(*texts, action.value),
                include_image=v.vlm is not None,
                task_id=task_id,
                step_id=step.id,
            )
        except (vision.VisionFailed, TimeoutError, NoClientError) as e:
            res.error = f"vision capture failed: {getattr(e, 'code', type(e).__name__)}"
            return False, False
        res.latency_ms["vision_capture"] = (time.perf_counter() - t0) * 1000
        point: Point | None = None
        frame: Rect | None = None
        source: str | None = None
        match = vision.ocr_find(shot, texts) if texts else None
        if match is not None and match.count == 1:
            point, frame, source = match.point, match.text.frame, "ocr"
        elif v.vlm is not None and shot.image is not None:
            target = ", ".join(texts) or (fp.label if fp and fp.label else step.goal)
            t1 = time.perf_counter()
            try:
                g = await vision.ground(v.vlm, shot, target, step.goal)
            except ProviderError as e:
                res.error = f"vlm grounding failed: {e.kind.value}"
                return False, False
            res.latency_ms["vlm"] = (time.perf_counter() - t1) * 1000
            if g.usage is not None and g.usage.cost_usd is not None:
                res.cost_usd += g.usage.cost_usd
            if g.point is not None and g.confidence >= VLM_MIN_CONFIDENCE:
                point, source = g.point, "vlm"
                frame = Rect(x=g.point.x - 12, y=g.point.y - 12, w=24, h=24)
        if point is None:
            if match is not None and match.count > 1:
                res.error = f"vision: {match.count} matches for {texts[0]!r} on screen"
            else:
                res.error = "vision: target not found on screen" + ("" if v.vlm else " (OCR only)")
            return False, False
        res.value_source = source
        res.baseline_hash = shot.state_hash
        action_id = f"{step.id}-{uuid.uuid4().hex[:8]}"
        preview = ActPreview(
            action_id=action_id,
            label=step.goal,
            target_frame=frame,
            step_index=index,
            step_count=count,
            preview_ms=self.preview_ms,
            risk=step.risk,
        )
        await self.server.broadcast("act.preview", preview, task_id=task_id, step_id=step.id)
        await asyncio.sleep(self.preview_ms / 1000)
        if self.interrupted.is_set():
            res.outcome, res.error = Outcome.cancelled, "interrupted"
            return False, True
        execute = ActExecute(
            action_id=action_id,
            action=action.model_copy(
                update={"target": ActionTarget(point=point), "bundle_id": self.bundle_id}
            ),
            state_hash=shot.state_hash,
            tier=Tier.T4,
            risk=step.risk,
        )
        t2 = time.perf_counter()
        try:
            reply = await self.server.request(
                "act.execute", execute, timeout=timeout_s_of(step) + 5, task_id=task_id, step_id=step.id
            )
        except (TimeoutError, NoClientError) as e:
            res.error = f"act.execute: {type(e).__name__}"
            return False, False
        res.latency_ms["act"] = (time.perf_counter() - t2) * 1000
        if isinstance(reply.payload, ErrorMessage):
            res.error = f"app error {reply.payload.code}"
            return False, False
        assert isinstance(reply.payload, ActResult)
        return await self._handle_result(reply.payload, res, step, task_id)

    # How long each step stays on screen in a show-only run (ADR-0030): long enough to read the label.
    SHOW_MS = 1800

    async def show(self, step: Step, index: int, count: int, task_id: str | None, *, label: str) -> bool:
        """Dry-run and Guide (ADR-0030): find the step's target on the current screen and preview it with
        `label`. Never sends act.execute, and never scrolls a page to reveal the target (that is acting).
        True when the target was found (or the step has none)."""
        action = step.action
        frame: Rect | None = None
        found = action.target is None
        if action.target is not None:
            try:
                r = await self.senses.perceive(
                    goal=step.goal,
                    bundle_id=self.bundle_id,
                    settle=True,
                    locate=[_target_query(action.target)],
                    task_id=task_id,
                    step_id=step.id,
                )
                cid = r.located[0].candidate_id if r.located else None
                if cid is not None:
                    frame = next(c.frame for c in r.candidates if c.id == cid)
                    found = True
            except (PerceptionFailed, TimeoutError, NoClientError):
                found = False
        if self.interrupted.is_set():
            return found
        preview = ActPreview(
            action_id=f"{step.id}-show-{uuid.uuid4().hex[:8]}",
            label=label,
            target_frame=frame,
            step_index=index,
            step_count=count,
            preview_ms=self.SHOW_MS,
            risk=step.risk,
        )
        await self.server.broadcast("act.preview", preview, task_id=task_id, step_id=step.id)
        await asyncio.sleep(self.SHOW_MS / 1000)
        return found

    async def _verify(self, step: Step, timeout_s: float, baseline: str | None = None) -> list[Check]:
        conds: list[Condition] = [step.postcondition, *(step.extra_postconditions or [])]
        return [await self.verifier.wait_until(c, timeout_s, baseline=baseline) for c in conds]

    @staticmethod
    def _needs_baseline(step: Step) -> bool:
        conds = [step.postcondition, *(step.extra_postconditions or [])]
        return any(c.type == ConditionType.screen_changed for c in conds)

    async def _attempt(
        self, step: Step, index: int, count: int, task_id: str | None, res: StepResult
    ) -> tuple[bool, bool]:
        """One try. Returns (action_ok, step_done)."""
        action = step.action
        timeout_s = (step.timeout_ms or 4000) / 1000
        if action.type == ActionType.wait_for:
            if action.condition is None:
                res.error = "wait_for needs a condition"
                return False, True
            check = await self.verifier.wait_until(
                action.condition, (action.timeout_ms or step.timeout_ms or 4000) / 1000
            )
            res.error = None if check.ok else f"wait_for timed out: {check.detail}"
            return check.ok, False

        # Locate the target on fresh state; the app re-finds it by fingerprint and pins it.
        target, frame, state_hash = None, None, None
        if action.target is not None:
            t0 = time.perf_counter()
            # Per-app preference: the base tier is looked at once, not waited on (it never has this target).
            deadline = time.monotonic() + (0.0 if res.quick_base else timeout_s)
            while True:
                try:
                    r = await self.senses.perceive(
                        goal=step.goal,
                        bundle_id=self.bundle_id,
                        settle=True,
                        locate=[_target_query(action.target)],
                        task_id=task_id,
                        step_id=step.id,
                        reveal=not getattr(
                            self.server, "show_only", False
                        ),  # never scroll in show-only modes
                    )
                except PerceptionFailed as e:
                    res.error = f"perception failed: {e.code}"
                    return False, False
                cid = r.located[0].candidate_id if r.located else None
                if cid is not None or time.monotonic() >= deadline or self.interrupted.is_set():
                    break
                await asyncio.sleep(0.15)
            res.latency_ms["perceive"] = (time.perf_counter() - t0) * 1000
            if cid is None:
                res.error = "target not found"
                return False, False
            cand = next(c for c in r.candidates if c.id == cid)
            target = ActionTarget(candidate_id=cid, fingerprint=action.target.fingerprint)
            frame, state_hash = cand.frame, r.state_hash
        elif self._needs_baseline(step):
            try:
                r = await self.senses.perceive(bundle_id=self.bundle_id, settle=True, max_candidates=1)
            except PerceptionFailed as e:
                res.error = f"perception failed: {e.code}"
                return False, False
            res.baseline_hash = r.state_hash  # baseline only: an untargeted action carries no state hash
        if state_hash is not None:
            res.baseline_hash = state_hash

        action_id = f"{step.id}-{uuid.uuid4().hex[:8]}"
        tier = self.senses.tier(self.bundle_id) or (Tier.T0 if action.type in T0_ACTIONS else Tier.T2)
        if action.type not in NO_SIDE_EFFECT:
            preview = ActPreview(
                action_id=action_id,
                label=step.goal,
                target_frame=frame,
                step_index=index,
                step_count=count,
                preview_ms=self.preview_ms,
                risk=step.risk,
            )
            t_prev = time.perf_counter()
            await self.server.broadcast("act.preview", preview, task_id=task_id, step_id=step.id)
            await asyncio.sleep(self.preview_ms / 1000)
            res.latency_ms["preview"] = (time.perf_counter() - t_prev) * 1000
        if self.interrupted.is_set():
            res.outcome, res.error = Outcome.cancelled, "interrupted"
            return False, True
        update: dict[str, object] = {"target": target}
        if target is None and action.bundle_id is None and self.bundle_id is not None:
            # Untargeted keys go to the task's app, never to whatever happens to be frontmost.
            update["bundle_id"] = self.bundle_id
        execute = ActExecute(
            action_id=action_id,
            action=action.model_copy(update=update),
            state_hash=state_hash,
            tier=tier,
            risk=step.risk,
        )
        t0 = time.perf_counter()
        try:
            payload = await self.senses.execute(
                execute,
                bundle_id=self.bundle_id,
                timeout=timeout_s + 5,
                task_id=task_id,
                step_id=step.id,
                cancel=self.interrupted,
            )
        except (TimeoutError, NoClientError) as e:
            res.error = f"act.execute: {type(e).__name__}"
            return False, False
        res.latency_ms["act"] = (time.perf_counter() - t0) * 1000
        if isinstance(payload, ErrorMessage):
            res.error = f"app error {payload.code}"
            return False, False
        return await self._handle_result(payload, res, step, task_id)

    async def _handle_result(
        self, result: ActResult, res: StepResult, step: Step, task_id: str | None
    ) -> tuple[bool, bool]:
        res.method, res.value = result.method, result.value
        if result.ok:
            return True, False
        code = result.error.code if result.error else ActErrorCode.failed
        res.error = f"{code.value}: {result.error.message if result.error else ''}"
        if code == ActErrorCode.handoff_required_secure_field:
            res.outcome = Outcome.handoff
            if self.announce_handoff:
                handoff = HandoffRequest(
                    request_id=f"h-{uuid.uuid4().hex[:8]}",
                    reason=HandoffReason.secure_field,
                    message="This is a password field. Please type it yourself, then say continue.",
                )
                await self.server.broadcast("handoff.request", handoff, task_id=task_id, step_id=step.id)
            return False, True
        if code in (ActErrorCode.cancelled, ActErrorCode.paused):
            res.outcome = Outcome.cancelled
            return False, True
        if code in (ActErrorCode.mode_refused, ActErrorCode.dry_run, ActErrorCode.busy):
            # The app's acting mode, or another VoxOS acting (ADR-0030): re-planning can't help. Stop, and say
            # why in the app's own words.
            res.outcome = Outcome.cancelled
            res.error = (
                result.error.message if result.error and result.error.message else None
            ) or code.value
            return False, True
        if code not in RETRYABLE:
            return False, True
        return False, False


class PlanRunner:
    """Runs a list of step contracts in order (L2 without re-planning, which arrives with the planner)."""

    def __init__(
        self,
        server: BrainServer,
        *,
        bundle_id: str | None = None,
        preview_ms: int = 250,
        senses: Senses | None = None,
    ) -> None:
        self.server = server
        self.interrupted = asyncio.Event()
        self.interrupt_reason: str | None = None
        self.loop = ActionLoop(
            server, bundle_id=bundle_id, preview_ms=preview_ms, interrupted=self.interrupted, senses=senses
        )
        server.on("user.interrupt", self._on_interrupt)

    async def _on_interrupt(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, UserInterrupt)
        self.interrupt_reason = msg.payload.reason.value
        self.interrupted.set()
        log.info("run interrupted", extra={"reason": self.interrupt_reason})

    async def _update(self, task_id: str, title: str, status: TaskStatus, views: list[TaskStepView]) -> None:
        upd = TaskUpdate(title=title, status=status, trace_id=task_id, steps=views)
        await self.server.broadcast("task.update", upd, task_id=task_id)

    async def run(
        self,
        plan: list[Step],
        *,
        title: str = "Scripted plan",
        task_id: str | None = None,
        on_step: Callable[[StepResult], Awaitable[None]] | None = None,
        before_step: Callable[[Step, str], Awaitable[None]] | None = None,
    ) -> RunResult:
        task_id = task_id or f"t-{uuid.uuid4().hex[:12]}"
        self.interrupted.clear()
        self.interrupt_reason = None
        views = [TaskStepView(id=s.id, goal=s.goal, status=StepStatus.pending) for s in plan]
        # Tells the app a run is active (arms takeover detection) and clears any earlier pause.
        await self._update(task_id, title, TaskStatus.running, views)
        results: list[StepResult] = []
        status = TaskStatus.done
        for i, step in enumerate(plan):
            views[i] = views[i].model_copy(update={"status": StepStatus.running})
            if before_step:
                await before_step(step, task_id)
            r = await self.loop.run_step(step, i, len(plan), task_id)
            results.append(r)
            if on_step:
                await on_step(r)
            step_status = {
                Outcome.verified: StepStatus.verified,
                Outcome.handoff: StepStatus.waiting_user,
                Outcome.cancelled: StepStatus.failed,
                Outcome.failed: StepStatus.failed,
            }[r.outcome]
            views[i] = views[i].model_copy(update={"status": step_status, "note": r.error})
            if r.outcome != Outcome.verified:
                status = {
                    Outcome.handoff: TaskStatus.waiting_user,
                    Outcome.cancelled: TaskStatus.paused,
                    Outcome.failed: TaskStatus.failed,
                }[r.outcome]
                break
        await self._update(task_id, title, status, views)
        return RunResult(status, results, self.interrupt_reason)
