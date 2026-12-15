"""S20 / Phase 11 (ADR-0023): desktop basics — apps without windows, app actions, a task that follows the
app it opens, the previous command as context, fewer needless confirmations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain import verifier as verifier_mod
from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.planner import PlanReply, ScreenView, to_plan
from voxos_brain.brain.verifier import Verifier
from voxos_brain.schemas.generated.common import ActionType, Condition, ConditionType
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.schemas.generated.step import Step

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app, step
from .test_task_loop import form_app, runner


def empty_view(bundle: str = "net.whatsapp.WhatsApp") -> ScreenView:
    return ScreenView.of(
        PerceiveResult.model_validate(
            {
                "app": {"bundle_id": bundle, "name": "WhatsApp"},
                "timestamp": 1,
                "state_hash": "h",
                "candidates": [],
                "secure_fields_present": False,
                "tree_empty": True,
            }
        )
    )


def plan_of(steps: list[dict[str, Any]], **kw: Any) -> Any:
    return to_plan(
        PlanReply.model_validate(reply(steps=steps, **kw)),
        empty_view(),
        "net.whatsapp.WhatsApp",
        step_timeout_ms=400,
    )


def test_a_running_app_without_a_window_is_a_screen_the_planner_can_use() -> None:
    assert "running but has no open window" in empty_view().render()


def test_quit_app_needs_its_bundle_id_and_checks_it_stopped() -> None:
    quit_ok = step("quit_app", None, check("app_not_running") | {"bundle_id": "com.google.Chrome"})
    quit_ok["bundle_id"] = "com.google.Chrome"
    p = plan_of([quit_ok], goal_check=[check("app_not_running") | {"bundle_id": "com.google.Chrome"}])
    assert p.valid, p.errors
    s = p.steps[0]
    assert s.action.type == ActionType.quit_app and s.action.bundle_id == "com.google.Chrome"
    assert s.postcondition.type == ConditionType.app_not_running
    assert not plan_of([step("quit_app", None, check("screen_changed"))]).valid


def test_window_actions_plan_without_a_target() -> None:
    p = plan_of(
        [
            step("close_window", None, check("screen_changed")),
            step("minimize_window", None, check("screen_changed")),
        ],
        finished=False,
    )
    assert p.valid, p.errors
    assert [s.action.type for s in p.steps] == [ActionType.close_window, ActionType.minimize_window]


async def test_app_not_running_check(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gone(*a: Any, **k: Any) -> Any:
        raise PerceptionFailed("perceive.app_not_running", "not running")

    monkeypatch.setattr(verifier_mod, "perceive", gone)
    v = Verifier(None, "com.x")  # type: ignore[arg-type]
    r = await v.check(Condition(type=ConditionType.app_not_running, bundle_id="com.google.Chrome"))
    assert r.ok


def _step(action: dict[str, Any]) -> Step:
    return Step.model_validate(
        {
            "id": "s1",
            "goal": "g",
            "action": action,
            "postcondition": {"type": "screen_changed"},
            "risk": "low",
            "reversible": True,
            "on_fail": "replan",
        }
    )


async def test_task_follows_the_app_it_opens_and_forgets_one_it_quits(voxos_home: Path) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]))
        r._follow_app(_step({"type": "open", "bundle_id": "com.google.Chrome"}))
        assert r.bundle_id == "com.google.Chrome" and r.loop.bundle_id == "com.google.Chrome"
        assert r.senses.dom_allowed is False  # the user's own Chrome: Accessibility tier
        r._follow_app(_step({"type": "quit_app", "bundle_id": "com.google.Chrome"}))
        assert r.bundle_id is None and r.verifier.bundle_id is None


async def test_previous_command_is_context_for_the_next(voxos_home: Path) -> None:
    app = form_app()
    good = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")
    llm = ScriptedLLM(
        [
            reply(steps=[good], goal_check=[check("element_value_equals", "c-name", value="Asha")]),
            reply("done", goal_check=[check("element_exists", "c-name")], message="Done."),
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        first = await r.run("Fill name Asha")
        second = await r.run("undo that")
    assert first.status == TaskStatus.done and second.status == TaskStatus.done
    assert "previous command" not in llm.prompts[0]
    assert "previous command" in llm.prompts[1] and "Fill name Asha" in llm.prompts[1]
