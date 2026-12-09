"""Command → skill (ADR-0017): matching, parameter filling (no guessing), the task loop running a skill."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from voxos_brain.brain.planner import Planner
from voxos_brain.config import Config, Timeouts
from voxos_brain.loops.task import TaskRunner
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.schemas.generated.skill import SkillParamType, SkillStatus
from voxos_brain.skills.compiler import compile_recording
from voxos_brain.skills.invoke import SkillLibrary, value_fits
from voxos_brain.skills.store import SkillStore

from .fakes import ScriptedLLM, ScriptedSelector, laya_picks, llm_picks, serve_app
from .test_skill_compiler import BUNDLE, form_recording
from .test_skill_replay import SimUser, form_app


def _store(tmp: Path) -> SkillStore:
    store = SkillStore(tmp / "skills")
    s = compile_recording(form_recording(), title="Add a client").skill
    store.add(s.model_copy(update={"status": SkillStatus.active}))
    return store


def fill(uses: bool = True, **values: str | None) -> dict[str, Any]:
    return {"uses_skill": uses, "params": [{"name": k, "value": v} for k, v in values.items()]}


CMD = "Add a client named Ravi Kumar, email ravi@kumar.example, category Company"


def test_value_fits() -> None:
    assert value_fits("ravi@kumar.example", SkillParamType.email)
    assert not value_fits("ravi at kumar", SkillParamType.email)
    assert value_fits("anything", SkillParamType.string)
    assert not value_fits("  ", SkillParamType.string)
    assert value_fits("1,200", SkillParamType.number) and not value_fits("twelve", SkillParamType.number)


async def test_prepare_fills_from_the_command_through_the_vault(tmp_path: Path) -> None:
    store = _store(tmp_path)
    llm = ScriptedLLM([fill(name="Ravi Kumar", email="[[EMAIL_1]]", category="Company")])
    inv = await SkillLibrary(store, llm).prepare(CMD, bundle_id=BUNDLE)
    assert inv is not None and inv.ready, (inv.missing, inv.rejected) if inv else None
    assert inv.values == {"name": "Ravi Kumar", "email": "ravi@kumar.example", "category": "Company"}
    assert "ravi@kumar.example" not in llm.prompts[0], "the email never left the Mac"
    assert "[[EMAIL_1]]" in llm.prompts[0]


async def test_prepare_never_guesses(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lib = SkillLibrary(store, ScriptedLLM([fill(name="Ravi Kumar", email=None, category="Company")]))
    inv = await lib.prepare("Add a client named Ravi Kumar, category Company", bundle_id=BUNDLE)
    assert inv is not None and not inv.ready and inv.missing == ["email"]
    # A value the command doesn't contain (the model made it up) is rejected.
    lib = SkillLibrary(store, ScriptedLLM([fill(name="Ravi Kumar", email="[[EMAIL_1]]", category="Firm")]))
    inv = await lib.prepare(CMD, bundle_id=BUNDLE)
    assert inv is not None and "category" in inv.rejected
    # Wrong type.
    lib = SkillLibrary(store, ScriptedLLM([fill(name="Ravi", email="Ravi", category="Company")]))
    inv = await lib.prepare("Add a client Ravi, email Ravi, category Company", bundle_id=BUNDLE)
    assert inv is not None and "email" in inv.rejected
    # The model says it's another request.
    lib = SkillLibrary(store, ScriptedLLM([fill(False, name=None, email=None, category=None)]))
    inv = await lib.prepare(CMD, bundle_id=BUNDLE)
    assert inv is not None and not inv.ready


async def test_prepare_matches_only_the_task_app_and_whole_titles(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lib = SkillLibrary(store, ScriptedLLM([fill(False, name=None, email=None, category=None)]))
    assert await lib.prepare(CMD, bundle_id="com.other.app") is None
    assert await lib.prepare("export the client list", bundle_id=BUNDLE) is None  # 'client' alone: 0.5
    # Word matching is loose ("add" + "client"): the model's uses_skill keeps it from running.
    inv = await lib.prepare("add a note for the client", bundle_id=BUNDLE)
    assert inv is not None and not inv.ready


async def test_task_loop_runs_a_matching_skill_without_planning(voxos_home: Path) -> None:
    store = _store(voxos_home)
    app = form_app()
    planner_llm = ScriptedLLM([])  # a planner call would fail the test
    lib = SkillLibrary(store, ScriptedLLM([fill(name="Ravi Kumar", email="[[EMAIL_1]]", category="Company")]))
    async with serve_app(voxos_home, app) as srv:
        runner = TaskRunner(
            srv,
            Config(timeouts=Timeouts(preview_ms=1)),
            planner=Planner(planner_llm, step_timeout_ms=400),
            selector=ScriptedSelector("laya", laya_picks(None)),
            second_opinion=ScriptedSelector("jev", llm_picks(None)),
            conversation=SimUser(),
            bundle_id=BUNDLE,
            skills=lib,
        )
        res = await runner.run(CMD)
    assert res.status == TaskStatus.done, res.message
    assert res.route_source == "skill" and res.skill is not None and res.skill["used"] is True
    assert res.planner_calls == 0 and planner_llm.prompts == []
    assert app.find("form_name").value == "Ravi Kumar"  # type: ignore[union-attr]
    v1 = store.get("add_a_client", 1)
    assert v1 is not None and v1.stats is not None and v1.stats.successes == 1


async def test_task_loop_plans_when_a_parameter_is_missing(voxos_home: Path) -> None:
    store = _store(voxos_home)
    lib = SkillLibrary(store, ScriptedLLM([fill(name="Ravi", email=None, category=None)]))
    planner_llm = ScriptedLLM(
        [
            {
                "intent": "multi_step",
                "requests": ["x"],
                "status": "refuse",
                "message": "no",
                "options": None,
                "steps": [],
                "finished_after_steps": False,
                "goal_check": [],
            }
        ]
    )
    async with serve_app(voxos_home, form_app()) as srv:
        runner = TaskRunner(
            srv,
            Config(timeouts=Timeouts(preview_ms=1)),
            planner=Planner(planner_llm, step_timeout_ms=400),
            selector=ScriptedSelector("laya", laya_picks(None)),
            second_opinion=None,
            conversation=SimUser(),
            bundle_id=BUNDLE,
            skills=lib,
        )
        res = await runner.run("Add a client named Ravi")
    assert (
        res.skill is not None and res.skill["used"] is False and res.skill["missing"] == ["email", "category"]
    )
    assert len(planner_llm.prompts) == 1, "fell back to planning"
