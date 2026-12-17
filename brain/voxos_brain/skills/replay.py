"""Skill replay (PRD §4.3 T1, §7.3; ADR-0016 §5, §7).

Binds the parameters, checks the skill's permissions, then runs every step through the same `ActionLoop` as a
planned step (guard, preview, verify on fresh state), with the tier recorded as T1. Before a step:
- watch mode (the validation run of a new skill): the user confirms each step;
- a high-risk step needs the user's confirmation, as always (§6.6);
- a secure field: VoxOS focuses it and hands off; the user types the secret and says continue.
Self-healing (ADR-0017, with a `Healer`): before a step, its target is re-located by fingerprint (T1). If it
isn't found, the healer finds the same element on the fresh screen (proposer + selector + second opinion, or
the user), the step runs on it with extra verification (tier T2), and the healed fingerprint replaces the old
one in every later step and condition. A postcondition that fails only because the element it checks was
renamed is healed the same way (never by asking the user) and checked again. A step that still fails stops the
replay safely.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.risk import RiskGate, risk_rank
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.action import ActionLoop, Outcome, StepResult
from voxos_brain.loops.conversation import Conversation
from voxos_brain.loops.task import extra_check
from voxos_brain.providers.base import Question
from voxos_brain.schemas import Skill, Step
from voxos_brain.schemas.generated.common import ElementQuery, Fingerprint, Risk, Tier
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceOption, ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffReason, HandoffRequest
from voxos_brain.schemas.generated.ipc.task_update import StepStatus, TaskStatus, TaskStepView, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_interrupt import UserInterrupt
from voxos_brain.schemas.generated.skill import SkillStats, SkillStatus

from .binding import BindError, bind_steps, resolve
from .compiler import is_handoff_step
from .heal import (
    NONE_ID,
    TEXT_BEARING,
    HealDecision,
    Healer,
    apply_heals,
    describe,
    fp_key,
    stale_fingerprints,
    unbind,
)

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
    # Self-healing: old fingerprint key → healed fingerprint, as in the skill's template (parameter values
    # turned back into placeholders; `versions.save_healed` applies them), and one record per decision.
    heals: dict[str, Fingerprint] = field(default_factory=dict)
    # Steps whose healed target reads riskier than before (step id → new risk); the healed version keeps it.
    heal_risks: dict[str, Risk] = field(default_factory=dict)
    heal_log: list[dict[str, object]] = field(default_factory=list)
    cost_usd: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == TaskStatus.done

    @property
    def healed(self) -> bool:
        return bool(self.heals)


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
        healer: Healer | None = None,
        interrupted: asyncio.Event | None = None,
    ) -> None:
        self.server = server
        self.conversation = conversation
        self.senses = senses or Senses(server)
        self.gate = risk_gate or RiskGate()
        self.preview_ms = preview_ms
        self.healer = healer
        self._bundle: str | None = None
        self._live: dict[str, Fingerprint] = {}  # bound old fingerprint key → healed (this replay's values)
        self._bound: dict[str, str] = {}
        self._max_risk = Risk.low
        # A caller that owns the interrupts (the task loop) passes its event; else the replay listens itself.
        self._own_interrupts = interrupted is None
        self.interrupted = interrupted or asyncio.Event()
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
        self._bundle = skill.app.bundle_id
        self._live, self._bound = {}, bound
        self._max_risk = skill.permissions.max_risk

        common = {
            "bundle_id": skill.app.bundle_id,
            "preview_ms": self.preview_ms,
            "interrupted": self.interrupted,
            "senses": self.senses,
            "announce_handoff": False,
            "allow_escalation": False,
            # Never repeat a performed action whose check failed: a second click undoes a toggle.
            "retry_unverified": False,
        }
        loop = ActionLoop(self.server, record_tier=Tier.T1, **common)  # type: ignore[arg-type]
        heal_loop = ActionLoop(self.server, **common)  # type: ignore[arg-type]  # healed steps: the app's tier (T2)
        # The running replay owns the interrupts (like TaskRunner and PlanRunner: one handler per type).
        if self._own_interrupts:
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
        for i, bound_step in enumerate(steps):
            step = apply_heals(bound_step, self._live)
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
            if self.healer is None:
                r = await loop.run_step(step, i, n, task_id)
            else:
                r = await self._run_healing(loop, heal_loop, step, i, n, task_id, res, title)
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
                    # Interrupted (voice, Esc, takeover) → paused; a question the user declined → cancelled.
                    Outcome.cancelled: TaskStatus.paused
                    if self.interrupted.is_set()
                    else TaskStatus.cancelled,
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

    # ---------------------------------------------------------------- self-healing (ADR-0017)

    async def _locatable(self, fp: Fingerprint, step: Step, task_id: str, timeout_s: float) -> bool:
        """T1: is the element found by its fingerprint on fresh state (waiting up to `timeout_s`)?"""
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                r = await self.senses.perceive(
                    goal=step.goal,
                    bundle_id=step.action.bundle_id or self._bundle,
                    settle=True,
                    locate=[ElementQuery(fingerprint=fp)],
                    max_candidates=1,
                    task_id=task_id,
                    step_id=step.id,
                    reveal=not getattr(self.server, "show_only", False),  # never scroll in show-only modes
                )
            except PerceptionFailed:
                return False
            if r.located and r.located[0].candidate_id is not None:
                return True
            if time.monotonic() >= deadline or self.interrupted.is_set():
                return False
            await asyncio.sleep(0.15)

    async def _heal(
        self,
        fp: Fingerprint,
        goal: str,
        step: Step,
        task_id: str,
        res: ReplayResult,
        title: str,
        *,
        risk: Risk,
        ask: bool,
        purpose: str,
    ) -> HealDecision:
        assert self.healer is not None
        try:
            p = await self.senses.perceive(
                goal=f"{goal} ({describe(fp)})",
                bundle_id=step.action.bundle_id or self._bundle,
                settle=True,
                include_text_bearing=(fp.role in TEXT_BEARING),
                max_candidates=40,
                task_id=task_id,
                step_id=step.id,
            )
        except PerceptionFailed as e:
            d = HealDecision()
            d.reasons.append(f"perception failed: {e.code}")
            return d
        d = await self.healer.resolve(
            fp,
            goal,
            p,
            risk=risk,
            ask=(lambda q, dec: self._ask_user(q, dec, step, task_id)) if ask else None,
            context=f"Skill: {title}",
            task_id=task_id,
            step_id=step.id,
        )
        if d.usage.cost_usd:
            res.cost_usd += d.usage.cost_usd
        res.heal_log.append({"step": step.id, "purpose": purpose, "was": describe(fp), **d.summary()})
        if d.ok and d.fingerprint is not None:
            self._live[fp_key(fp)] = d.fingerprint
            res.heals[fp_key(unbind(fp, self._bound))] = unbind(d.fingerprint, self._bound)
        return d

    async def _ask_user(self, q: Question, d: HealDecision, step: Step, task_id: str) -> str | None:
        """Flow G: VoxOS can't find the element; the user names it (the models' picks first) or stops."""
        ids = [
            i for i in dict.fromkeys([d.proposed, d.selector_choice, d.second_opinion]) if i and i != NONE_ID
        ]
        labels = {o.id: o.label for o in q.options}
        options = [ChoiceOption(id=i, label=labels[i]) for i in ids if i in labels][:3]
        options.append(ChoiceOption(id=NONE_ID, label="None of these: stop"))
        req = ChoiceRequest(
            request_id=f"ch-{uuid.uuid4().hex[:8]}",
            question=f"I can't find what this step used ({step.goal}). Which one is it now?",
            options=options,
        )
        chosen = await self.conversation.choose(req, task_id=task_id)
        return None if chosen in (None, NONE_ID) else chosen

    async def _run_healing(
        self,
        loop: ActionLoop,
        heal_loop: ActionLoop,
        step: Step,
        i: int,
        n: int,
        task_id: str,
        res: ReplayResult,
        title: str,
    ) -> StepResult:
        timeout_s = (step.timeout_ms or 4000) / 1000
        target = step.action.target.fingerprint if step.action.target is not None else None
        pre: list[dict[str, object]] = []
        run_loop = loop
        if target is not None and not await self._locatable(target, step, task_id, timeout_s):
            pre = [{"tier": Tier.T1.value, "attempts": 1, "result": "target not found"}]
            if self.interrupted.is_set():
                return StepResult(step.id, Outcome.cancelled, error="interrupted", tiers=pre)
            d = await self._heal(
                target, step.goal, step, task_id, res, title, risk=step.risk, ask=True, purpose="target"
            )
            if not d.ok or d.candidate is None:
                why = "; ".join(d.reasons) or "no match"
                return StepResult(
                    step.id, Outcome.failed, attempts=1, error=f"target not found; not healed ({why})",
                    tiers=[*pre, {"tier": Tier.T2.value, "attempts": 0, "result": "not healed"}],
                )  # fmt: skip
            step = apply_heals(step, self._live)
            # The new element's own words decide its risk ("Save" healed to "Submit form" is high risk).
            new_risk = self.gate.assess(
                goal=step.goal,
                planner_risk=step.risk,
                target_text=d.candidate.title or d.candidate.label or "",
                target_role=d.candidate.role,
                bundle_id=self._bundle,
            ).risk
            if risk_rank(new_risk) > risk_rank(step.risk):
                step = step.model_copy(update={"risk": new_risk})
                res.heal_risks[step.id] = new_risk
            # Picking the element is not consent to a risky action: a high-risk or newly riskier healed step
            # is always confirmed, with the new target named.
            if step.risk == Risk.high or risk_rank(step.risk) > risk_rank(self._max_risk):
                ok = await self.conversation.confirm(
                    ConfirmRequest(
                        request_id=f"r-{uuid.uuid4().hex[:8]}",
                        title=f"I can't find {describe(target)}. "
                        f"Use '{d.candidate.title or d.candidate.label}' "
                        f"for: {step.goal}?",
                        kind=ConfirmKind.risk,
                        risk=step.risk,
                        readback=[],
                    ),
                    task_id=task_id,
                )
                if not ok:
                    return StepResult(step.id, Outcome.cancelled, error="not confirmed", tiers=pre)
            extra = extra_check(step)
            if extra is not None:  # a healed target is always verified twice (PRD §5.4 "act verified")
                step = step.model_copy(
                    update={"extra_postconditions": [*(step.extra_postconditions or []), extra]}
                )
            run_loop = heal_loop
        r = await run_loop.run_step(step, i, n, task_id)
        r.tiers = [*pre, *r.tiers]
        if pre:
            r.first_try_ok = False
        if (
            r.outcome == Outcome.failed
            and r.method is not None
            and (r.error or "").startswith("postcondition failed")
            and not self.interrupted.is_set()
        ):
            await self._heal_checks(run_loop, step, r, task_id, res, title)
        return r

    async def _heal_checks(
        self, loop: ActionLoop, step: Step, r: StepResult, task_id: str, res: ReplayResult, title: str
    ) -> None:
        """The action ran but its check failed: if the check names elements that were renamed, heal those (no
        questions to the user) and check again. Updates `r` in place."""
        conds = [step.postcondition, *(step.extra_postconditions or [])]
        stale: dict[str, Fingerprint] = {}
        for c in conds:
            for fp in stale_fingerprints(c, self._live):
                stale.setdefault(fp_key(fp), fp)
        healed = False
        for fp in stale.values():
            if await self._locatable(fp, step, task_id, 0.0):
                continue
            d = await self._heal(
                fp, f"check that '{step.goal}' worked", step, task_id, res, title, risk=Risk.low, ask=False,
                purpose="check",
            )  # fmt: skip
            healed = healed or d.ok
        if not healed:
            return
        fixed = apply_heals(step, self._live)
        for c in [fixed.postcondition, *(fixed.extra_postconditions or [])]:
            chk = await loop.verifier.wait_until(c, 2.0, baseline=r.baseline_hash)
            if not chk.ok:
                r.error = f"{r.error}; after healing the check: {chk.detail}"
                return
        r.outcome, r.error, r.first_try_ok = Outcome.verified, None, False
        if r.tiers:
            r.tiers[-1] = {**r.tiers[-1], "result": Outcome.verified.value, "healed_check": True}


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
