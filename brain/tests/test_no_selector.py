"""No local decision model (ADR-0033): selector auto/none, and the gate's fast path for plain text entry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.gates import DecisionGate
from voxos_brain.config import Config, Providers, Thresholds
from voxos_brain.loops.task import TaskRunner
from voxos_brain.providers import registry
from voxos_brain.schemas.generated.common import Action, ActionType, Risk
from voxos_brain.schemas.generated.ipc.perceive_result import Candidate, PerceiveResult
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

from .fakes import ScriptedLLM, ScriptedSelector, check, llm_picks, reply, serve_app, step
from .test_task_loop import SET_NAME, cfg, form_app


def cand(cid: str, role: str, title: str | None, **kw: Any) -> Candidate:
    return Candidate.model_validate(
        {
            "id": cid,
            "role": role,
            "title": title,
            "enabled": True,
            "focused": False,
            "frame": {"x": 0, "y": 0, "w": 10, "h": 10},
            "source": "ax",
            **kw,
        }
    )


NAME = cand("c1", "AXTextField", "Name")
EMAIL = cand("c2", "AXTextField", "Email")
SAVE = cand("c3", "AXButton", "Save")
SET = Action(type=ActionType.set_value, value="Asha")


def gate(selector: Any = None) -> DecisionGate:
    return DecisionGate(selector, None, Thresholds(), None)


@pytest.mark.parametrize(
    ("kind", "risk", "planned", "cands", "allowed"),
    [
        (ActionType.set_value, Risk.low, "c1", [NAME, EMAIL, SAVE], True),
        (ActionType.type_text, Risk.low, "c1", [NAME, EMAIL], True),
        (ActionType.click, Risk.low, "c3", [NAME, SAVE], False),  # a press: never without a model
        (ActionType.set_value, Risk.medium, "c1", [NAME, EMAIL], False),  # not low risk
        (
            ActionType.set_value,
            Risk.low,
            "c1",
            [NAME, cand("c9", "AXTextField", "name")],
            False,
        ),  # two "name"
        (ActionType.set_value, Risk.low, "c4", [cand("c4", "AXTextField", None), EMAIL], False),  # unnamed
        (ActionType.set_value, Risk.low, "c5", [cand("c5", "AXSecureTextField", "Password"), EMAIL], False),
        (ActionType.set_value, Risk.low, "c3", [NAME, SAVE], False),  # not a text field
        (None, Risk.low, "c1", [NAME, EMAIL], False),  # unknown action
    ],
)
def test_fast_allow_rules(
    kind: ActionType | None, risk: Risk, planned: str, cands: list[Candidate], allowed: bool
) -> None:
    action = Action(type=kind, value="Asha") if kind is not None else None
    why = gate().fast_allow(action, risk, planned, cands)
    assert (why is not None) == allowed, why


def test_fast_allow_never_applies_with_a_local_selector() -> None:
    g = gate(ScriptedSelector("laya", lambda _q, _x: None))  # type: ignore[arg-type,return-value]
    assert g.fast_allow(SET, Risk.low, "c1", [NAME, EMAIL]) is None


@pytest.mark.parametrize(
    ("value", "allowed"),
    [("Asha", True), ("आशा शर्मा", True), ("Hi\n", False), ("a\tb", False), ("x\r", False), ("\x1b[A", False)],
)
def test_fast_allow_takes_one_plain_line_only(value: str, allowed: bool) -> None:
    """A line break could submit a form or send a message: that text goes to the second opinion."""
    for kind in (ActionType.set_value, ActionType.type_text):
        why = gate().fast_allow(Action(type=kind, value=value), Risk.low, "c1", [NAME, EMAIL])
        assert (why is not None) == allowed


async def test_a_second_field_with_the_name_beyond_the_options_still_counts() -> None:
    """The gate offers ≤ 15 options, but the name must be unique on the whole screen."""
    fields = [NAME, *(cand(f"x{i}", "AXTextField", f"Field {i}") for i in range(20))]

    async def verdict(cands: list[Candidate]) -> str:
        p = PerceiveResult.model_construct(candidates=cands)  # type: ignore[call-arg]
        r = await gate().decide(
            state="s", step_goal="Name", planned_id="c1", perception=p, risk=Risk.low, action=SET
        )
        return r.verdict.value

    assert await verdict(fields) == "act_verified"
    assert await verdict([*fields, cand("dup", "AXTextField", "Name")]) == "ask_user"


def test_selector_auto_follows_the_laya_extra(monkeypatch: pytest.MonkeyPatch, voxos_home: Path) -> None:
    monkeypatch.setattr(registry, "laya_installed", lambda: False)
    assert registry.build_selectors(Config(), voxos_home) == (None, None)
    none = Config(providers=Providers(selector="none"))
    monkeypatch.setattr(registry, "laya_installed", lambda: True)
    assert registry.build_selectors(none, voxos_home) == (None, None)


async def test_a_task_without_a_local_selector(voxos_home: Path) -> None:
    """Typing into the named field needs no model; pressing Save still asks the cloud second opinion."""
    app = form_app()
    save = step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")
    llm = ScriptedLLM([reply(steps=[SET_NAME, save], goal_check=[check("element_exists", text="Saved:")])])
    second_calls: list[str] = []

    def second(qid: str, q: Any) -> Any:
        second_calls.append(qid)
        return llm_picks("c-save")(qid, q)

    async with serve_app(voxos_home, app) as srv:
        from voxos_brain.brain.planner import Planner
        from voxos_brain.loops.session import PolicyConversation

        r = TaskRunner(
            srv,
            cfg(),
            planner=Planner(llm, step_timeout_ms=400),
            selector=None,
            second_opinion=ScriptedSelector("jev", second),
            conversation=PolicyConversation(confirm_answer=True),
            bundle_id="com.fake",
        )
        res = await r.run("Fill name Asha and save")
    assert res.status == TaskStatus.done, res.message
    assert app.find("name").value == "Asha"  # type: ignore[union-attr]
    reasons = [g["reasons"] for g in res.gates]
    assert any("fast allow" in x for x in reasons[0]), reasons
    assert len(second_calls) == 1, "only the press asked the second opinion"
