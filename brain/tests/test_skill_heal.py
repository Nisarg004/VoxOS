"""Self-healing (PRD §7.3, ADR-0017): proposer, healing decisions, fingerprint substitution."""

from __future__ import annotations

from voxos_brain.config import Thresholds
from voxos_brain.providers.base import Decision, Question
from voxos_brain.schemas import Step
from voxos_brain.schemas.generated.common import Fingerprint, Risk
from voxos_brain.schemas.generated.ipc.perceive_result import Candidate, PerceiveResult
from voxos_brain.skills.heal import (
    NONE_ID,
    Healer,
    apply_heals,
    fp_key,
    healed_fingerprint,
    propose,
    stale_fingerprints,
    text_similarity,
)

from .fakes import ScriptedSelector, laya_picks, llm_picks


def cand(
    cid: str,
    role: str = "AXButton",
    title: str | None = None,
    near: list[str] | None = None,
    ident: str | None = None,
    label: str | None = None,
) -> Candidate:
    return Candidate(
        id=cid,
        role=role,
        title=title,
        label=label,
        identifier=ident,
        enabled=True,
        focused=False,
        frame={"x": 0, "y": 0, "w": 10, "h": 10},
        source="ax",
        nearby_text=near,
        path_fingerprint=f"/w/{cid}",
    )


def perception(cands: list[Candidate]) -> PerceiveResult:
    return PerceiveResult.model_validate(
        {
            "app": {"bundle_id": "com.voxos.bench", "name": "Bench"},
            "window": {"title": "VoxOS Test Bench"},
            "timestamp": 1,
            "state_hash": "sha256:x",
            "candidates": [c.model_dump(mode="json", exclude_none=True) for c in cands],
            "secure_fields_present": False,
        }
    )


SAVE = Fingerprint(
    identifier="form_save", role="AXButton", title="Save", near_text=["Name", "Email", "Clear all"]
)

# Variant B of the bench form, identifiers renamed (an app update).
VARIANT_B = [
    cand("c1", "AXButton", "Reset form", ["Full name", "Email address"], ident="el-1"),
    cand("c2", "AXButton", "Save changes", ["Full name", "Email address", "Reset form"], ident="el-2"),
    cand("c3", "AXTextField", None, ["Full name"], ident="el-3", label="Full name"),
    cand("c4", "AXStaticText", "Client Form", [], ident="el-4"),
]


def test_text_similarity() -> None:
    assert text_similarity("Save", "Save changes") >= 0.75
    # A closer string wins over a bare subset ("Sort by client" → "Sort: client", not the "Client" header).
    assert text_similarity("Sort by client", "Sort: client") > text_similarity("Sort by client", "Client")
    assert text_similarity("Clients", "Client List") > 0  # plurals fold
    assert text_similarity("Export", "Export…") == 1.0
    assert text_similarity("Save", "Reset form") == 0.0
    assert text_similarity("", "Save") == 0.0
    assert text_similarity("Open sheet", "Add note…") == 0.0


def test_propose_prefers_same_role_similar_text_and_neighbours() -> None:
    props = propose(SAVE, VARIANT_B)
    assert props[0].candidate.id == "c2"
    assert all(p.candidate.role == "AXButton" for p in props), "never another role"
    assert props[0].score > props[1].score + 0.3


def test_propose_ignores_the_stale_identifier_and_path() -> None:
    # A candidate that kept the old identifier text but is a different role must not win.
    cands = [cand("x", "AXTextField", "Save", ident="form_save"), *VARIANT_B]
    assert propose(SAVE, cands)[0].candidate.id == "c2"


def test_fp_key_and_apply_heals_rewrites_targets_and_conditions() -> None:
    step = Step.model_validate(
        {
            "id": "s1",
            "goal": "Type the name",
            "risk": "low",
            "reversible": True,
            "on_fail": "escalate_tier",
            "action": {
                "type": "set_value",
                "target": {"fingerprint": {"identifier": "form_name", "role": "AXTextField"}},
                "value": "Ravi",
            },
            "postcondition": {
                "type": "element_value_equals",
                "query": {"fingerprint": {"identifier": "form_name", "role": "AXTextField"}},
                "value": "Ravi",
            },
            "precondition": {
                "type": "element_exists",
                "query": {"fingerprint": {"identifier": "form_name", "role": "AXTextField"}},
            },
        }
    )
    old = step.action.target.fingerprint  # type: ignore[union-attr]
    assert old is not None
    new = Fingerprint(identifier="el-3", role="AXTextField", label="Full name")
    healed = apply_heals(step, {fp_key(old): new})
    assert healed.action.target.fingerprint == new  # type: ignore[union-attr]
    assert healed.postcondition.query.fingerprint == new  # type: ignore[union-attr]
    assert healed.precondition.query.fingerprint == new  # type: ignore[union-attr]
    assert apply_heals(step, {}) == step
    assert [fp_key(f) for f in stale_fingerprints(step.postcondition, {})] == [fp_key(old)]
    assert stale_fingerprints(step.postcondition, {fp_key(old): new}) == []


def test_healed_fingerprint_is_rich() -> None:
    fp = healed_fingerprint(VARIANT_B[1])
    assert fp.identifier == "el-2" and fp.title == "Save changes" and fp.role == "AXButton"
    assert fp.near_text == ["Full name", "Email address", "Reset form"]


def _healer(laya: object, jev: object | None = None) -> Healer:
    return Healer(
        ScriptedSelector("laya", laya),  # type: ignore[arg-type]
        ScriptedSelector("jev", jev) if jev else None,  # type: ignore[arg-type]
        Thresholds(),
    )


async def test_heal_proposer_and_selector_agree_low_risk() -> None:
    d = await _healer(laya_picks("c2")).resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low)
    assert d.ok and d.candidate is not None and d.candidate.id == "c2"
    assert d.fingerprint is not None and d.fingerprint.identifier == "el-2"
    assert d.second_opinion is None  # not needed
    assert d.question is not None and NONE_ID in [o.id for o in d.question.options]


async def test_heal_disagreement_needs_the_second_opinion() -> None:
    d = await _healer(laya_picks("c1"), llm_picks("c2")).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low
    )
    assert d.ok and d.candidate is not None and d.candidate.id == "c2", d.reasons
    d = await _healer(laya_picks("c1"), llm_picks("c1")).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low
    )
    assert not d.ok, "the second opinion sided with the selector against the proposer: no heal"
    d = await _healer(laya_picks("c1")).resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low)
    assert not d.ok and any("second opinion" in r for r in d.reasons)


async def test_heal_medium_risk_always_needs_the_second_opinion() -> None:
    d = await _healer(laya_picks("c2")).resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.medium)
    assert not d.ok
    d = await _healer(laya_picks("c2"), llm_picks("c2")).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.medium
    )
    assert d.ok and d.second_opinion == "c2"


async def test_heal_low_selector_confidence_needs_the_second_opinion() -> None:
    d = await _healer(laya_picks("c2", p=0.6)).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low
    )
    assert not d.ok
    d = await _healer(laya_picks("c2", p=0.6), llm_picks("c2")).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low
    )
    assert d.ok


async def test_heal_without_a_proposal_needs_selector_and_second_opinion() -> None:
    # "Form" → "Details": nothing textual links them; only the two models can.
    old = Fingerprint(
        identifier="nav_form", role="AXStaticText", title="Form", near_text=["Clients", "Filings"]
    )
    cands = [
        cand("d", "AXStaticText", "Details", ["Directory", "Returns"]),
        cand("e", "AXStaticText", "Directory", ["Details", "Returns"]),
    ]
    d = await _healer(laya_picks("d")).resolve(old, "Open the form", perception(cands), risk=Risk.low)
    assert not d.ok and d.proposed is None
    d = await _healer(laya_picks("d"), llm_picks("d")).resolve(
        old, "Open the form", perception(cands), risk=Risk.low
    )
    assert d.ok and d.candidate is not None and d.candidate.id == "d"


async def test_heal_none_of_these_and_no_candidates() -> None:
    def none_pick(q: Question) -> str:
        return NONE_ID

    d = await _healer(laya_picks(none_pick), llm_picks(NONE_ID)).resolve(
        SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low
    )
    assert not d.ok
    d = await _healer(laya_picks("c2")).resolve(SAVE, "Click Save", perception([VARIANT_B[3]]), risk=Risk.low)
    assert not d.ok and "no AXButton" in " ".join(d.reasons)


async def test_heal_without_selector_falls_back_to_second_opinion_agreeing_with_proposer() -> None:
    h = Healer(None, ScriptedSelector("jev", llm_picks("c2")), Thresholds())
    d = await h.resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low)
    assert d.ok
    h = Healer(None, None, Thresholds())
    d = await h.resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low)
    assert not d.ok


async def test_heal_asks_the_user_when_models_disagree() -> None:
    asked: list[object] = []

    async def ask(q: Question, d: object) -> str | None:
        asked.append(q)
        return "c2"

    h = _healer(laya_picks("c1"), llm_picks("c1"))
    d = await h.resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low, ask=ask)
    assert d.ok and d.asked_user and d.candidate is not None and d.candidate.id == "c2"

    async def no(q: Question, d: object) -> str | None:
        return None

    d = await h.resolve(SAVE, "Click Save", perception(VARIANT_B), risk=Risk.low, ask=no)
    assert not d.ok and d.asked_user


async def test_heal_without_a_proposal_asks_the_second_opinion_even_if_the_selector_hedges() -> None:
    # "Autosave" → "Save automatically": no words in common. Laya hedges with "none" but ranks the right
    # checkbox first among the real ones; the second opinion picks the same one → heal.
    old = Fingerprint(identifier="toggle_autosave", role="AXCheckBox", label="Autosave")
    cands = [
        cand("a", "AXCheckBox", label="Cloud sync"),
        cand("b", "AXCheckBox", label="Save automatically"),
        cand("c", "AXCheckBox", label="Dark appearance"),
    ]

    def hedge(qid: str, q: Question) -> Decision:
        probs = {"a": 0.05, "b": 0.3, "c": 0.05, NONE_ID: 0.6}
        return Decision("choice", "laya", choice=NONE_ID, probabilities=probs, answer_confidence=0.6)

    d = await _healer(hedge, llm_picks("b")).resolve(
        old, "Turn on Autosave", perception(cands), risk=Risk.low
    )
    assert d.ok and d.candidate is not None and d.candidate.id == "b", d.reasons
    d = await _healer(hedge, llm_picks("a")).resolve(
        old, "Turn on Autosave", perception(cands), risk=Risk.low
    )
    assert not d.ok, "the models disagree on the element"
    d = await _healer(hedge, llm_picks(NONE_ID)).resolve(
        old, "Turn on Autosave", perception(cands), risk=Risk.low
    )
    assert not d.ok


async def test_shadow_selector_is_logged_never_acted_on_and_nameless_elements_are_not_offered() -> None:
    cands = [*VARIANT_B, cand("x", "AXButton")]  # an unnamed button: nothing for a model to judge
    h = Healer(
        ScriptedSelector("planner", llm_picks("c2")),
        ScriptedSelector("jev", llm_picks("c2")),
        Thresholds(),
        shadow=ScriptedSelector("laya", laya_picks("c1")),
    )
    d = await h.resolve(SAVE, "Click Save", perception(cands), risk=Risk.low)
    assert d.ok and d.candidate is not None and d.candidate.id == "c2"
    assert d.shadow_choice == "c1" and d.summary()["shadow"] == "c1"
    assert d.question is not None and "x" not in [o.id for o in d.question.options]


def test_for_models_uses_the_planner_model() -> None:
    from voxos_brain.providers.llm_selector import LLMSelector

    from .fakes import ScriptedLLM

    h = Healer.for_models(ScriptedLLM([]), None, Thresholds())
    assert isinstance(h.selector, LLMSelector) and h.shadow is None


def test_apply_heals_also_updates_the_check_text() -> None:
    # The compiler checks an appeared element by fingerprint *and* its text (ADR-0017 §3): a heal swaps both.
    item = {"identifier": "ctx_copy_id", "role": "AXMenuItem", "title": "Copy ID"}
    cond = {"type": "element_exists", "query": {"fingerprint": item, "title_contains": "Copy ID"}}
    target = {"fingerprint": {"identifier": "t", "role": "AXStaticText"}}
    step = Step.model_validate(
        {
            "id": "s1",
            "goal": "Right-click",
            "risk": "low",
            "reversible": True,
            "on_fail": "escalate_tier",
            "action": {"type": "right_click", "target": target},
            "postcondition": cond,
        }
    )
    old = Fingerprint(identifier="ctx_copy_id", role="AXMenuItem", title="Copy ID")
    new = Fingerprint(identifier="el-1", role="AXMenuItem", title="Copy client ID")
    q = apply_heals(step, {fp_key(old): new}).postcondition.query
    assert q is not None and q.fingerprint == new and q.title_contains == "Copy client ID"
