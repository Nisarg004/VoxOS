"""Skill replay (PRD §4.3 T1, §7.3; ADR-0016 §5, §7).

Binds the parameters, checks the skill's permissions, then runs every step through the same `ActionLoop` as a
planned step (guard, preview, verify on fresh state), with the tier recorded as T1. Before a step:
- watch mode (the validation run of a new skill): the user confirms each step;
- a high-risk step needs the user's confirmation, as always (§6.6);
- a secure field: VoxOS focuses it and hands off; the user types the secret and says continue.
A step that fails stops the replay safely (self-healing arrives in S14).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.risk import RiskGate, risk_rank
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.action import ActionLoop, Outcome, StepResult
from voxos_brain.loops.conversation import Conversation
from voxos_brain.schemas import Skill, Step
from voxos_brain.schemas.generated.common import Risk, Tier
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffReason, HandoffRequest
from voxos_brain.schemas.generated.ipc.task_update import StepStatus, TaskStatus, TaskStepView, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_interrupt import UserInterrupt
from voxos_brain.schemas.generated.skill import SkillStats, SkillStatus

from .binding import BindError, bind_steps, resolve
from .compiler import is_handoff_step

log = logging.getLogger("voxos.skills.replay")


class ReplayRefused(Exception):
    """The skill may not run as asked (permissions, status, parameters). Nothing was done."""


@dataclass
class ReplayResult:
    skill: str
    version: int
    status: TaskStatus
    steps: list[StepResult] = field(default_factory=list)
    error: str | None = None
    interrupt: str | None = None
    latency_ms: float = 0.0
    task_id: str = ""

    @property
    def ok(self) -> bool:
        return self.status == TaskStatus.done


def _target_text(step: Step) -> tuple[str, str | None]:
    t = step.action.target
    fp = t.fingerprint if t is not None else None
    if fp is None:
        return "", None
    return fp.title or fp.label or "", fp.role


def check_permissions(skill: Skill, steps: list[Step], gate: RiskGate) -> None:
    """A bound plan may not be riskier than the skill allows, nor act in another app."""
    if skill.app.bundle_id not in skill.permissions.apps:
        raise ReplayRefused(f"{skill.skill} may not act in {skill.app.bundle_id}")
    allowed = risk_rank(skill.permissions.max_risk)
    for s in steps:
        if s.action.bundle_id and s.action.bundle_id not in skill.permissions.apps:
            raise ReplayRefused(f"step {s.id} acts in {s.action.bundle_id}, which the skill may not use")
        text, role = _target_text(s)
        risk = gate.assess(
            goal=s.goal,
            planner_risk=s.risk,
            target_text=text,
            target_role=role,
            bundle_id=skill.app.bundle_id,
        ).risk
        if risk_rank(risk) > allowed:
            raise ReplayRefused(
                f"step {s.id} ({s.goal}) is {risk.value} risk; "
                f"the skill allows {skill.permissions.max_risk.value}"
            )


class SkillReplayer:
    def __init__(
        self,
        server: BrainServer,
        conversation: Conversation,
        *,
        senses: Senses | None = None,
        risk_gate: RiskGate | None = None,
        preview_ms: int = 250,
    ) -> None:
        self.server = server
        self.conversation = conversation
        self.senses = senses or Senses(server)
        self.gate = risk_gate or RiskGate()
        self.preview_ms = preview_ms
        self.interrupted = asyncio.Event()
        self.interrupt_reason: str | None = None

    async def _on_interrupt(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, UserInterrupt)
        self.interrupt_reason = msg.payload.reason.value
        self.interrupted.set()

    async def _update(self, task_id: str, title: str, status: TaskStatus, views: list[TaskStepView]) -> None:
        upd = TaskUpdate(title=title, status=status, trace_id=task_id, steps=views)
        try:
            await self.server.broadcast("task.update", upd, task_id=task_id)
        except Exception:
            log.debug("task.update broadcast failed")

    async def run(
        self,
        skill: Skill,
        values: dict[str, str],
        *,
        watch: bool = False,
        task_id: str | None = None,
        defaults_from_examples: bool = False,
    ) -> ReplayResult:
        task_id = task_id or f"t-{uuid.uuid4().hex[:12]}"
        res = ReplayResult(skill.skill, skill.version, TaskStatus.failed, task_id=task_id)
        if not watch and skill.status != SkillStatus.active:
            raise ReplayRefused(
                f"{skill.skill} v{skill.version} is {skill.status.value if skill.status else 'draft'}"
            )
        try:
            bound = resolve(skill, values, defaults_from_examples=defaults_from_examples)
            steps = bind_steps(skill, bound)
        except BindError as e:
            raise ReplayRefused(str(e)) from e
        check_permissions(skill, steps, self.gate)

        loop = ActionLoop(
            self.server,
            bundle_id=skill.app.bundle_id,
            preview_ms=self.preview_ms,
            interrupted=self.interrupted,
            senses=self.senses,
            announce_handoff=False,
            record_tier=Tier.T1,
            allow_escalation=False,
        )
        # The running replay owns the interrupts (like TaskRunner and PlanRunner: one handler per type).
        self.server.on("user.interrupt", self._on_interrupt)
        self.interrupted.clear()
        self.interrupt_reason = None
        title = skill.title or skill.skill
        views = [TaskStepView(id=s.id, goal=s.goal, status=StepStatus.pending, tier=Tier.T1) for s in steps]
        await self._update(task_id, title, TaskStatus.running, views)
        t0 = time.perf_counter()
        status = TaskStatus.done
        n = len(steps)
        readback = [ReadbackField(label=k, value=v) for k, v in bound.items()]
        for i, step in enumerate(steps):
            ask: ConfirmKind | None = ConfirmKind.step if watch else None
            if step.risk == Risk.high:
                ask = ConfirmKind.risk  # a risky step is always confirmed as such, in watch mode too
            if ask is not None:
                req = ConfirmRequest(
                    request_id=f"r-{uuid.uuid4().hex[:8]}",
                    title=f"Step {i + 1} of {n}: {step.goal}",
                    kind=ask,
                    risk=step.risk,
                    readback=readback,
                )
                if not await self.conversation.confirm(req, task_id=task_id):
                    res.error = f"you stopped before step {i + 1} ({step.goal})"
                    status = TaskStatus.cancelled
                    views[i] = views[i].model_copy(
                        update={"status": StepStatus.skipped, "note": "not confirmed"}
                    )
                    break
            views[i] = views[i].model_copy(update={"status": StepStatus.running})
            await self._update(task_id, title, TaskStatus.running, views)
            r = await loop.run_step(step, i, n, task_id)
            res.steps.append(r)
            if r.outcome == Outcome.verified and is_handoff_step(step):
                views[i] = views[i].model_copy(update={"status": StepStatus.waiting_user})
                await self._update(task_id, title, TaskStatus.waiting_user, views)
                done = await self.conversation.handoff(
                    HandoffRequest(
                        request_id=f"h-{uuid.uuid4().hex[:8]}",
                        reason=HandoffReason.secure_field,
                        message="Please type it yourself (VoxOS never types passwords), then say continue.",
                    ),
                    task_id=task_id,
                )
                if not done:
                    res.error = "the secure field was not completed"
                    status = TaskStatus.cancelled
                    break
            step_status = {
                Outcome.verified: StepStatus.verified,
                Outcome.handoff: StepStatus.waiting_user,
                Outcome.cancelled: StepStatus.failed,
                Outcome.failed: StepStatus.failed,
            }[r.outcome]
            views[i] = views[i].model_copy(
                update={"status": step_status, "note": r.error, "latency_ms": r.latency_ms.get("step")}
            )
            if r.outcome != Outcome.verified:
                status = {
                    Outcome.handoff: TaskStatus.waiting_user,
                    Outcome.cancelled: TaskStatus.paused,
                    Outcome.failed: TaskStatus.failed,
                }[r.outcome]
                res.error = f"step {i + 1} ({step.goal}): {r.error}"
                break
        res.latency_ms = (time.perf_counter() - t0) * 1000
        res.status = status
        res.interrupt = self.interrupt_reason
        await self._update(task_id, title, status, views)
        log.info(
            "skill replayed",
            extra={"skill": skill.skill, "version": skill.version, "status": status.value, "watch": watch},
        )
        return res


def record_run(skill: Skill, ok: bool) -> Skill:
    """Stats after one replay (the bandit and suspension rules use them in S14)."""
    st = skill.stats or SkillStats()
    runs = (st.runs or 0) + 1
    successes = (st.successes or 0) + (1 if ok else 0)
    stats = st.model_copy(
        update={
            "runs": runs,
            "successes": successes,
            "consecutive_failures": 0 if ok else (st.consecutive_failures or 0) + 1,
            "success_rate": round(successes / runs, 4),
        }
    )
    return skill.model_copy(update={"stats": stats})
