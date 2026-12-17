"""Decision gate (PRD §5.4) for a step's target, and the done gate (§5.5).

The planner names a target on the screen it saw. Before acting, the decision model (Laya, local) chooses
among the ≤15 candidates of a fresh perception for the step's goal, with the planner's target pinned in. Then
(ADR-0008):

- Laya agrees, p ≥ 0.90, margin ≥ 0.25, risk low → act.
- Laya agrees, 0.75 ≤ p (or a small margin), risk low → act with extra verification (two checks).
- Laya agrees, p ≥ 0.75, risk medium/high → the second opinion (Jev Router) must agree → act verified.
- Laya agrees but p < 0.75 → no higher tier before Phase 5: second opinion agrees → act verified.
- Laya disagrees with the planner → second opinion agrees with the planner → act verified.
- Top two within 0.05 on a medium/high-risk step → ask the user.
- Selector unavailable → second opinion as the selector: agrees → act verified.
- No local selector at all (ADR-0033): one plain line into a uniquely named, non-secure text field at low
  risk needs no model (`fast_allow`) → act verified; everything else goes to the second opinion as above.
- Anything else → ask the user.

High risk additionally always needs the user's confirmation (the task loop asks after this gate).
The second opinion gives no probabilities: it can confirm or veto, never satisfy a threshold alone.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from voxos_brain.brain.background import Background
from voxos_brain.config import Thresholds
from voxos_brain.learning.decision_log import Decision as LoggedDecision
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.providers.base import Decision, Option, Question, Selector, Usage
from voxos_brain.providers.errors import ProviderError
from voxos_brain.schemas.generated.common import Action, ActionType, Risk
from voxos_brain.schemas.generated.ipc.perceive_result import Candidate, PerceiveResult

log = logging.getLogger("voxos.brain.gates")

RISK_LEVELS = ("low", "medium", "high")


class Verdict(StrEnum):
    act = "act"
    act_verified = "act_verified"  # act, then require two independent postcondition checks
    ask_user = "ask_user"


@dataclass
class GateResult:
    verdict: Verdict
    candidate_id: str  # the target to act on (the planner's pick unless the user chose otherwise)
    p: float | None = None
    margin: float | None = None
    selector_choice: str | None = None
    second_opinion: str | None = None
    model_risk: Risk | None = None
    reasons: list[str] = field(default_factory=list)
    options: list[Candidate] = field(default_factory=list)  # for ask_user: the candidates to offer
    decision_ids: list[int] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)  # cloud usage (second opinion)
    latency_ms: dict[str, float] = field(default_factory=dict)


FAST_ALLOW_ACTIONS = {ActionType.set_value, ActionType.type_text, ActionType.focus}
TEXT_ENTRY_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}


def _has_text(c: Candidate) -> bool:
    return bool(c.title or c.label or c.placeholder or (c.value and not c.value_redacted))


def candidate_label(c: Candidate) -> str:
    text = c.title or c.label or c.value or c.placeholder or c.identifier or ""
    role = c.role.removeprefix("AX")
    return f"{' '.join(text.split())[:60]} ({role})" if text else role


def candidate_description(c: Candidate) -> str:
    bits = []
    if c.nearby_text:
        bits.append("near " + ", ".join(c.nearby_text[:3]))
    if c.value and c.value != c.title and not c.value_redacted:
        bits.append(f"value {c.value[:40]}")
    if c.identifier:
        bits.append(f"id {c.identifier}")
    return "; ".join(bits)


def target_question(step_goal: str, candidates: list[Candidate]) -> Question:
    return Question(
        type="choice",
        instructions=f"Which on-screen element should be used to: {step_goal}?",
        options=tuple(
            Option(id=c.id, label=candidate_label(c), description=candidate_description(c))
            for c in candidates
        ),
    )


def risk_question(step_goal: str) -> Question:
    return Question(
        type="score",
        instructions=(
            f"How risky is this computer action: {step_goal}? High means it sends, pays, deletes, submits or "
            "cannot be undone."
        ),
        levels=RISK_LEVELS,
    )


class DecisionGate:
    def __init__(
        self,
        selector: Selector | None,
        second_opinion: Selector | None,
        thresholds: Thresholds,
        decisions: DecisionLog | None = None,
        shadow: Selector | None = None,
    ) -> None:
        self.selector = selector
        # Shadow mode (ADR-0021): a candidate version answers the target question too; logged, never acted on.
        self.shadow = shadow
        self.second = second_opinion
        self.t = thresholds
        self.decisions = decisions
        # "bench" when the decisions are asked on scripted eval runs to collect labels (ADR-0020).
        self.source: str = "live"
        self.background = Background()  # shadow answers, off the critical path (ADR-0022)

    async def drain(self) -> None:
        """Wait for shadow answers still being asked (end of a session, tests)."""
        await self.background.drain()

    def _log(
        self,
        d: Decision,
        q: Question,
        state: str,
        latency_ms: float,
        *,
        task_id: str | None,
        step_id: str | None,
        question_type: str,
        shadow: bool = False,
    ) -> int | None:
        if self.decisions is None:
            return None
        return self.decisions.record(
            LoggedDecision(
                question_type=question_type,  # type: ignore[arg-type]
                question=q.instructions,
                options=[o.model_dump() for o in q.options]
                or [{"id": str(i), "label": lv} for i, lv in enumerate(q.levels)],
                probabilities=d.probabilities or {},
                provider=d.provider,
                chosen=d.choice if d.choice is not None else (str(d.score) if d.score is not None else None),
                state_summary={"state": state},
                tier="T2",
                task_id=task_id,
                step_id=step_id,
                latency_ms=latency_ms,
                shadow=shadow,
                source=self.source,  # type: ignore[arg-type]
            )
        )

    async def _ask_shadow(self, q: Question, state: str, task_id: str | None, step_id: str | None) -> None:
        assert self.shadow is not None
        t0 = time.perf_counter()
        try:
            out = await self.shadow.decide(state, {"target": q})
        except Exception as e:  # a shadow never affects the run
            log.warning("shadow decision failed", extra={"error": type(e).__name__})
            return
        self._log(
            out.answers["target"],
            q,
            state,
            (time.perf_counter() - t0) * 1000,
            task_id=task_id,
            step_id=step_id,
            question_type="choice",
            shadow=True,
        )

    async def model_risk(
        self, state: str, step_goal: str, *, task_id: str | None, step_id: str | None
    ) -> Risk | None:
        """Decision-model risk for a step without a target (PRD §5.5). Shadow only (ADR-0008)."""
        if self.selector is None:
            return None
        q = risk_question(step_goal)
        t0 = time.perf_counter()
        try:
            res = await self.selector.decide(state, {"risk": q})
        except ProviderError:
            return None
        d = res.answers["risk"]
        self._log(
            d,
            q,
            state,
            (time.perf_counter() - t0) * 1000,
            task_id=task_id,
            step_id=step_id,
            question_type="score",
            shadow=True,
        )
        return Risk(RISK_LEVELS[d.score]) if d.score is not None else None

    def fast_allow(
        self, action: Action | None, risk: Risk, planned_id: str, cands: list[Candidate]
    ) -> str | None:
        """Gate tier 2 (ADR-0033, Freefall's `fast_allow`): no decision model at all for plain low-risk text
        entry into a uniquely named, non-secure text field, when there is no local selector (the alternative
        is a cloud call per small step). Presses, shortcuts, text with a line break or other control character
        (it could submit a form or send a message) and anything not low risk never qualify. `cands` must be
        everything perceived, not the pruned decision options: the name has to be unique on the screen."""
        if self.selector is not None or risk != Risk.low or action is None:
            return None
        if action.type not in FAST_ALLOW_ACTIONS or not (action.value or "").isprintable():
            return None
        planned = next((c for c in cands if c.id == planned_id), None)
        if planned is None or planned.role not in TEXT_ENTRY_ROLES or planned.value_redacted:
            return None
        if planned.subrole == "AXSecureTextField" or planned.role == "AXSecureTextField":
            return None
        name = (planned.title or planned.label or planned.placeholder or "").strip().lower()
        if not name:
            return None
        same = [c for c in cands if (c.title or c.label or c.placeholder or "").strip().lower() == name]
        if len(same) != 1:
            return None
        return f"fast allow: low-risk {action.type.value} into the only field named {name!r}"

    async def decide(
        self,
        *,
        state: str,
        step_goal: str,
        planned_id: str,
        perception: PerceiveResult,
        risk: Risk,
        task_id: str | None = None,
        step_id: str | None = None,
        action: Action | None = None,
    ) -> GateResult:
        # Elements with no readable text give a decision model nothing to decide on (measured in S6: Laya
        # preferred an unnamed "Button"); they are offered only when the planner chose one.
        named = [c for c in perception.candidates if c.id == planned_id or _has_text(c)]
        cands = named[: self.t.max_candidates]
        if not any(c.id == planned_id for c in cands):
            pinned = next((c for c in perception.candidates if c.id == planned_id), None)
            if pinned is not None:
                cands = [pinned, *cands[: self.t.max_candidates - 1]]
        res = GateResult(Verdict.ask_user, planned_id, options=cands)
        if len(cands) < 2:
            # Nothing to choose between: the planner's target is the only eligible element.
            res.verdict, res.p = Verdict.act, 1.0
            res.reasons.append("single candidate")
            if risk == Risk.medium:
                res.verdict = Verdict.act_verified
            return res
        if (why := self.fast_allow(action, risk, planned_id, perception.candidates)) is not None:
            res.verdict = Verdict.act_verified  # still the extra check on the field's value
            res.reasons.append(why)
            return res
        q = target_question(step_goal, cands)
        rq = risk_question(step_goal)
        laya: Decision | None = None
        # A step that is not low risk always needs the second opinion (§5.4: only low risk acts on Laya
        # alone), so it is asked at the same time as Laya instead of after it (ADR-0022).
        early: asyncio.Task[Any] | None = None
        t1 = time.perf_counter()
        if risk != Risk.low and self.second is not None:
            early = asyncio.get_running_loop().create_task(self.second.decide(state, {"target": q}))
        t0 = time.perf_counter()
        if self.selector is not None:
            try:
                out = await self.selector.decide(state, {"target": q, "risk": rq})
                laya = out.answers["target"]
                rd = out.answers.get("risk")
                if rd is not None and rd.score is not None:
                    res.model_risk = Risk(RISK_LEVELS[rd.score])
                    self._log(
                        rd,
                        rq,
                        state,
                        0.0,
                        task_id=task_id,
                        step_id=step_id,
                        question_type="score",
                        shadow=True,
                    )
            except ProviderError as e:
                res.reasons.append(f"selector unavailable: {e.kind}")
        res.latency_ms["selector"] = (time.perf_counter() - t0) * 1000
        if self.shadow is not None:
            self.background.spawn(self._ask_shadow(q, state, task_id, step_id), "shadow decision")
        if laya is not None:
            if (
                lid := self._log(
                    laya,
                    q,
                    state,
                    res.latency_ms["selector"],
                    task_id=task_id,
                    step_id=step_id,
                    question_type="choice",
                )
            ) is not None:
                res.decision_ids.append(lid)
            res.selector_choice = laya.choice
            probs = laya.probabilities or {}
            res.p = probs.get(planned_id, 0.0) if probs else laya.answer_confidence
            ranked = sorted(probs.values(), reverse=True)
            res.margin = (ranked[0] - ranked[1]) if len(ranked) > 1 else None
            agree = laya.choice == planned_id
            top_p = ranked[0] if ranked else (laya.answer_confidence or 0.0)
            if risk != Risk.low and len(ranked) > 1 and ranked[0] - ranked[1] < self.t.ambiguity_gap:
                res.reasons.append(
                    f"two candidates within {self.t.ambiguity_gap} on a {risk.value}-risk step"
                )
                if early is not None:
                    early.cancel()
                    with contextlib.suppress(BaseException):
                        await early
                return res  # ask_user
            if (
                agree
                and risk == Risk.low
                and top_p >= self.t.act_direct_p
                and (res.margin or 0) >= self.t.act_direct_margin
            ):
                res.verdict = Verdict.act
                res.reasons.append(f"selector agrees, p {top_p:.2f}, margin {res.margin or 0:.2f}")
                return res
            if agree and risk == Risk.low and top_p >= self.t.act_verified_p:
                res.verdict = Verdict.act_verified
                res.reasons.append(
                    f"selector agrees, p {top_p:.2f} (< {self.t.act_direct_p} or small margin)"
                )
                return res
            if agree and top_p >= self.t.act_verified_p:
                res.reasons.append(
                    f"selector agrees, p {top_p:.2f}; {risk.value} risk needs a second opinion"
                )
            elif agree:
                res.reasons.append(f"selector agrees but p {top_p:.2f} < {self.t.act_verified_p}")
            else:
                res.reasons.append(f"selector chose {laya.choice}, planner chose {planned_id}")
        # Second opinion (Jev Router): must agree with the planner's target.
        if self.second is None:
            res.reasons.append("no second opinion configured")
            return res
        if early is None:
            t1 = time.perf_counter()
        try:
            out2 = await early if early is not None else await self.second.decide(state, {"target": q})
        except ProviderError as e:
            res.reasons.append(f"second opinion unavailable: {e.kind}")
            res.latency_ms["second_opinion"] = (time.perf_counter() - t1) * 1000
            return res
        res.latency_ms["second_opinion"] = (time.perf_counter() - t1) * 1000
        res.usage = out2.usage
        d2 = out2.answers["target"]
        if (
            sid := self._log(
                d2,
                q,
                state,
                res.latency_ms["second_opinion"],
                task_id=task_id,
                step_id=step_id,
                question_type="choice",
            )
        ) is not None:
            res.decision_ids.append(sid)
        res.second_opinion = d2.choice
        if d2.choice == planned_id:
            res.verdict = Verdict.act_verified
            res.reasons.append("second opinion agrees with the planner")
        else:
            res.reasons.append(f"second opinion chose {d2.choice}")
        return res
