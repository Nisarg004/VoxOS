"""Self-healing (PRD §7.3, ADR-0017): re-locate a skill element whose fingerprint no longer matches.

When a replayed step's element is gone (an app update renamed it, moved it, relabelled it), the healer
looks at a fresh perception and decides which element, if any, is the same one:

1. **Proposer** (deterministic, `propose`): candidates of the **same role** only, scored by how much their
   visible text resembles the old title/label and how much their neighbours resemble the old neighbours. The
   stale identifier and path are ignored (they are what changed).
2. **Decision** (PRD §5.4 thresholds): a selector chooses among the same-role candidates that have readable
   text, plus "none of these". In the product that selector is the **planner model** (`Healer.for_models`),
   not Laya: in the S14 self_heal runs Laya picked the wrong element in 8 of 8 disagreements with the second
   opinion, so it runs in shadow here (logged, never acted on) until calibration (ADR-0017, as ADR-0008).
   - proposer and selector agree, p ≥ act_verified_p, low risk → heal;
   - medium/high risk, a disagreement, low selector confidence, or no proposal → the second opinion must agree
     (with the proposer, or, without a proposal, with the real element the selector ranks highest);
   - otherwise → ask the user (flow G), or fail safely.
   A healed step always runs with extra verification (two checks), and a high-risk one is confirmed by the
   user with the new target named (the replayer does that).
3. **Substitution** (`apply_heals`): a healed fingerprint replaces the old one everywhere in the skill (later
   targets, preconditions, postconditions), keyed by the old fingerprint.

No embeddings (ADR-0007); the decision log records every healing question.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from voxos_brain.brain.gates import _has_text, candidate_description, candidate_label
from voxos_brain.config import Thresholds
from voxos_brain.learning.decision_log import Decision as LoggedDecision
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.providers.base import Decision, Option, Question, Selector, StructuredLLM, Usage
from voxos_brain.providers.errors import ProviderError
from voxos_brain.providers.llm_selector import LLMSelector
from voxos_brain.schemas import Step
from voxos_brain.schemas.generated.common import Condition, Fingerprint, Risk
from voxos_brain.schemas.generated.ipc.perceive_result import Candidate, PerceiveResult

NONE_ID = "none"
NONE_LABEL = "None of these does the same job"
PROPOSE_MIN = 0.4  # below this the proposer has no opinion
PROPOSE_GAP = 0.15  # the best proposal must lead the next one by this much
TEXT_WEIGHT, NEAR_WEIGHT = 0.65, 0.35
_WORD = re.compile(r"[a-z0-9ऀ-ॿ]+")
# Roles whose AXValue is their visible text (static text); a text field's value is user content, not a name.
TEXT_BEARING = {"AXStaticText", "AXCell", "AXHeading"}

AskUser = Callable[[Question, "HealDecision"], Awaitable[str | None]]


def _fold(word: str) -> str:
    """Plural folding: "clients" ~ "client", "filings" ~ "filing" (never shorter than 3 letters)."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _words(text: str | None) -> set[str]:
    return {_fold(w) for w in _WORD.findall((text or "").lower())}


def text_similarity(a: str | None, b: str | None) -> float:
    """Word overlap: the mean of Jaccard and containment. "Save" vs "Save changes" → 0.75; a closer string
    beats a bare subset ("Sort by client": "Sort: client" 0.83 > "Client" 0.67)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    inter = len(wa & wb)
    if inter == 0:
        return 0.0
    jaccard = inter / len(wa | wb)
    containment = inter / min(len(wa), len(wb))
    return round((jaccard + containment) / 2, 4)


def _texts(c: Candidate) -> list[str]:
    out = [t for t in (c.title, c.label, c.placeholder) if t]
    if c.role in TEXT_BEARING and c.value and not c.value_redacted:
        out.append(c.value)
    return out


def _near_similarity(old: Sequence[str] | None, new: Sequence[str] | None) -> float:
    wa = set().union(*(_words(t) for t in old)) if old else set()
    wb = set().union(*(_words(t) for t in new)) if new else set()
    if not wa or not wb:
        return 0.0
    return round(len(wa & wb) / len(wa | wb), 4)


@dataclass
class Proposal:
    candidate: Candidate
    score: float
    text: float
    near: float


def propose(old: Fingerprint, candidates: Sequence[Candidate]) -> list[Proposal]:
    """Same-role candidates scored against the old fingerprint, best first (identifier and path ignored)."""
    old_texts = [t for t in (old.title, old.label) if t]
    out: list[Proposal] = []
    for c in candidates:
        if old.role is not None and c.role != old.role:
            continue
        texts = _texts(c)
        ts = max((text_similarity(a, b) for a in old_texts for b in texts), default=0.0)
        ns = _near_similarity(old.near_text, c.nearby_text)
        score = TEXT_WEIGHT * ts + NEAR_WEIGHT * ns if old_texts else ns
        out.append(Proposal(c, round(score, 4), ts, ns))
    return sorted(out, key=lambda p: p.score, reverse=True)


def fp_key(fp: Fingerprint) -> str:
    """The identity of an old fingerprint in a skill (what a heal replaces)."""
    if fp.identifier:
        return f"id:{fp.identifier}"
    return "fp:" + json.dumps(
        {"role": fp.role, "title": fp.title, "label": fp.label, "path": fp.path}, sort_keys=True
    )


def healed_fingerprint(c: Candidate) -> Fingerprint:
    """A fingerprint for the healed element, rich enough to heal again next time (title + neighbours)."""
    fp: dict[str, Any] = {"role": c.role}
    if c.identifier:
        fp["identifier"] = c.identifier
    if c.subrole:
        fp["subrole"] = c.subrole
    if c.title:
        fp["title"] = c.title
    elif c.label:
        fp["label"] = c.label
    if c.nearby_text:
        fp["near_text"] = list(c.nearby_text[:3])
    if c.path_fingerprint:
        fp["path"] = c.path_fingerprint
    return Fingerprint.model_validate(fp)


def unbind(fp: Fingerprint, values: Mapping[str, str]) -> Fingerprint:
    """The fingerprint with this replay's parameter values turned back into `{name}` placeholders, so a healed
    version never keeps one run's values ("Saved: Ravi" → "Saved: {name}")."""
    pairs = sorted(((v, k) for k, v in values.items() if len(v) >= 2), key=lambda p: len(p[0]), reverse=True)

    def sub(text: str | None) -> str | None:
        if not text:
            return text
        for v, k in pairs:
            text = text.replace(v, f"{{{k}}}")
        return text

    upd: dict[str, Any] = {"title": sub(fp.title), "label": sub(fp.label)}
    if fp.near_text:
        upd["near_text"] = [sub(t) or "" for t in fp.near_text]
    return fp.model_copy(update=upd)


def _swap(obj: Any, heals: Mapping[str, Fingerprint]) -> Any:
    if isinstance(obj, dict):
        fp = obj.get("fingerprint")
        out = {k: _swap(v, heals) for k, v in obj.items()}
        if isinstance(fp, dict):
            new = heals.get(fp_key(Fingerprint.model_validate(fp)))
            if new is not None:
                out["fingerprint"] = new.model_dump(mode="json", exclude_none=True)
                # A check that also needs the element's text (ADR-0017 §3) needs the healed element's text.
                old_text = fp.get("title") or fp.get("label")
                if old_text and out.get("title_contains") == old_text:
                    out["title_contains"] = new.title or new.label or old_text
        return out
    if isinstance(obj, list):
        return [_swap(v, heals) for v in obj]
    return obj


def apply_heals(step: Step, heals: Mapping[str, Fingerprint]) -> Step:
    """The step with every healed fingerprint (targets and conditions) replaced."""
    if not heals:
        return step
    return Step.model_validate(_swap(step.model_dump(mode="json", exclude_none=True), heals))


def _condition_fps(obj: Any) -> list[Fingerprint]:
    out: list[Fingerprint] = []
    if isinstance(obj, dict):
        fp = obj.get("fingerprint")
        if isinstance(fp, dict):
            out.append(Fingerprint.model_validate(fp))
        for k, v in obj.items():
            if k != "fingerprint":
                out += _condition_fps(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _condition_fps(v)
    return out


def stale_fingerprints(cond: Condition | None, heals: Mapping[str, Fingerprint]) -> list[Fingerprint]:
    """Fingerprints a condition names that haven't been healed yet (unique, in order)."""
    if cond is None:
        return []
    seen: set[str] = set()
    out: list[Fingerprint] = []
    for fp in _condition_fps(cond.model_dump(mode="json", exclude_none=True)):
        k = fp_key(fp)
        if k not in heals and k not in seen:
            seen.add(k)
            out.append(fp)
    return out


def describe(fp: Fingerprint) -> str:
    role = (fp.role or "element").removeprefix("AX")
    text = fp.title or fp.label
    s = f"{role} '{text}'" if text else role
    if fp.near_text:
        s += " near " + ", ".join(fp.near_text[:4])
    return s


@dataclass
class HealDecision:
    ok: bool = False
    candidate: Candidate | None = None
    fingerprint: Fingerprint | None = None
    proposed: str | None = None  # the proposer's candidate id
    proposal_score: float | None = None
    selector_choice: str | None = None
    p: float | None = None
    second_opinion: str | None = None
    shadow_choice: str | None = None  # Laya's pick, logged only
    asked_user: bool = False
    reasons: list[str] = field(default_factory=list)
    question: Question | None = None
    options: list[Candidate] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_ms: dict[str, float] = field(default_factory=dict)
    decision_ids: list[int] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "chosen": candidate_label(self.candidate) if self.candidate is not None else None,
            "proposed": self.proposed,
            "proposal_score": self.proposal_score,
            "selector": self.selector_choice,
            "p": None if self.p is None else round(self.p, 3),
            "second_opinion": self.second_opinion,
            "shadow": self.shadow_choice,
            "asked_user": self.asked_user,
            "reasons": self.reasons,
            # What each side picked, readable (the ids are only meaningful within one perception).
            "options": {c.id: candidate_label(c) for c in self.options},
        }


class Healer:
    def __init__(
        self,
        selector: Selector | None,
        second_opinion: Selector | None,
        thresholds: Thresholds,
        decisions: DecisionLog | None = None,
        *,
        shadow: Selector | None = None,
    ) -> None:
        self.selector = selector
        self.second = second_opinion
        self.t = thresholds
        self.decisions = decisions
        self.shadow = shadow  # asked and logged, never acted on

    @classmethod
    def for_models(
        cls,
        planner: StructuredLLM,
        second_opinion: Selector | None,
        thresholds: Thresholds,
        decisions: DecisionLog | None = None,
        *,
        shadow: Selector | None = None,
    ) -> Healer:
        """Product configuration: the planner model chooses, the second opinion must agree, Laya in shadow."""
        return cls(LLMSelector(planner), second_opinion, thresholds, decisions, shadow=shadow)

    def _log(
        self,
        d: Decision,
        q: Question,
        state: str,
        ms: float,
        task_id: str | None,
        step_id: str | None,
        *,
        shadow: bool = False,
    ) -> int | None:
        if self.decisions is None:
            return None
        return self.decisions.record(
            LoggedDecision(
                question_type="choice",
                question=q.instructions,
                options=[o.model_dump() for o in q.options],
                probabilities=d.probabilities or {},
                provider=d.provider,
                chosen=d.choice,
                state_summary={"state": state, "purpose": "heal"},
                tier="T1",
                task_id=task_id,
                step_id=step_id,
                latency_ms=ms,
                shadow=shadow,
            )
        )

    async def _ask_model(
        self,
        sel: Selector,
        key: str,
        state: str,
        q: Question,
        d: HealDecision,
        task_id: str | None,
        step_id: str | None,
        *,
        shadow: bool = False,
    ) -> Decision | None:
        t0 = time.perf_counter()
        try:
            out = await sel.decide(state, {"target": q})
        except ProviderError as e:
            d.reasons.append(f"{key} unavailable: {e.kind}")
            return None
        finally:
            d.latency_ms[key] = (time.perf_counter() - t0) * 1000
        if out.usage.cost_usd is not None:
            d.usage = Usage(cost_usd=(d.usage.cost_usd or 0.0) + out.usage.cost_usd)
        dec = out.answers["target"]
        if (lid := self._log(dec, q, state, d.latency_ms[key], task_id, step_id, shadow=shadow)) is not None:
            d.decision_ids.append(lid)
        return dec

    async def resolve(
        self,
        old: Fingerprint,
        goal: str,
        perception: PerceiveResult,
        *,
        risk: Risk,
        ask: AskUser | None = None,
        context: str = "",
        task_id: str | None = None,
        step_id: str | None = None,
    ) -> HealDecision:
        d = HealDecision()
        # Elements without readable text give a model nothing to judge (as in the decision gate).
        props = propose(old, [c for c in perception.candidates if _has_text(c)])
        if not props:
            d.reasons.append(f"no {old.role or 'matching'} element on the screen")
            return d
        best = props[0]
        if best.score >= PROPOSE_MIN and (len(props) == 1 or best.score - props[1].score >= PROPOSE_GAP):
            d.proposed, d.proposal_score = best.candidate.id, best.score
        else:
            d.reasons.append(f"no clear proposal (best {best.score:.2f})")
        cands = [p.candidate for p in props][: self.t.max_candidates - 1]
        d.options = cands
        by_id = {c.id: c for c in cands}
        q = Question(
            type="choice",
            instructions=(
                f"The step '{goal}' used a {describe(old)}, which is no longer found: the app may have been "
                "updated, so its label can be reworded and its place changed. Which on-screen element does the "
                "same job now? Choose none only if no element does."
            ),
            options=(
                *(
                    Option(id=c.id, label=candidate_label(c), description=candidate_description(c))
                    for c in cands
                ),
                Option(id=NONE_ID, label=NONE_LABEL),
            ),
        )
        d.question = q
        state = (
            f"{context}\nApp: {perception.app.name or perception.app.bundle_id}\n"
            f"Window: {perception.window.title if perception.window else ''}\nStep: {goal}\n"
            f"Was: {describe(old)}"
        ).strip()

        laya = (
            await self._ask_model(self.selector, "selector", state, q, d, task_id, step_id)
            if self.selector
            else None
        )
        if self.shadow is not None:
            sh = await self._ask_model(self.shadow, "shadow", state, q, d, task_id, step_id, shadow=True)
            d.shadow_choice = sh.choice if sh is not None else None
        confident = False
        if laya is not None:
            d.selector_choice = laya.choice
            probs = laya.probabilities or {}
            d.p = (
                probs.get(laya.choice or "", laya.answer_confidence or 0.0)
                if probs
                else laya.answer_confidence
            )
            ranked = sorted(probs.values(), reverse=True)
            confident = (d.p or 0.0) >= self.t.act_verified_p
            if risk != Risk.low and len(ranked) > 1 and ranked[0] - ranked[1] < self.t.ambiguity_gap:
                d.reasons.append(f"two options within {self.t.ambiguity_gap} on a {risk.value}-risk step")
                return await self._ask(d, q, by_id, ask)
        elif self.selector is None:
            d.reasons.append("no selector configured")

        # Who must the second opinion agree with?
        needs: str | None = None
        if d.proposed is not None and laya is not None and laya.choice == d.proposed and confident:
            if risk == Risk.low:
                d.reasons.append(f"proposer and selector agree (p {d.p:.2f})")
                return self._heal(d, by_id[d.proposed])
            needs = d.proposed
            d.reasons.append(f"proposer and selector agree; {risk.value} risk needs a second opinion")
        elif d.proposed is not None:
            needs = d.proposed
            d.reasons.append(
                f"selector chose {d.selector_choice} (p {d.p or 0:.2f}), proposer {d.proposed}"
                if laya is not None
                else "proposer only"
            )
        elif laya is not None and (top := self._top_real(laya, by_id)) is not None:
            # No deterministic proposal: Laya's best real element (it may hedge with "none" when the label was
            # reworded) must be the second opinion's independent pick.
            needs = top
            d.reasons.append(
                f"no proposal; selector ranks {top} first (choice {laya.choice}, p {d.p or 0:.2f})"
            )
        if needs is not None:
            if self.second is None:
                d.reasons.append("no second opinion configured")
            else:
                d2 = await self._ask_model(self.second, "second_opinion", state, q, d, task_id, step_id)
                if d2 is not None:
                    d.second_opinion = d2.choice
                    if d2.choice == needs:
                        d.reasons.append("second opinion agrees")
                        return self._heal(d, by_id[needs])
                    d.reasons.append(f"second opinion chose {d2.choice}")
        return await self._ask(d, q, by_id, ask)

    @staticmethod
    def _top_real(laya: Decision, by_id: Mapping[str, Candidate]) -> str | None:
        """The real element (not "none") the selector ranks highest."""
        probs = {k: v for k, v in (laya.probabilities or {}).items() if k in by_id}
        if probs:
            return max(probs, key=lambda k: probs[k])
        return laya.choice if laya.choice in by_id else None

    def _heal(self, d: HealDecision, c: Candidate) -> HealDecision:
        d.ok, d.candidate, d.fingerprint = True, c, healed_fingerprint(c)
        return d

    async def _ask(
        self, d: HealDecision, q: Question, by_id: Mapping[str, Candidate], ask: AskUser | None
    ) -> HealDecision:
        if ask is None:
            return d
        d.asked_user = True
        choice = await ask(q, d)
        if choice is None or choice not in by_id:
            d.reasons.append("the user didn't pick an element")
            return d
        d.reasons.append("the user picked it")
        return self._heal(d, by_id[choice])
