"""Acting modes (ADR-0030): the app reports its mode; Dry-run and Guide show steps and never act; the app's
mode refusals and another acting VoxOS stop a task instead of re-planning."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from voxos_brain.ipc.server import BrainServer
from voxos_brain.schemas.generated.common import ActingMode
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app, step
from .test_fast_s21 import handled
from .test_task_loop import SET_NAME, form_app, runner

SAVE = step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")
DONE = [check("element_exists", text="Saved:")]
NAMED = [check("element_value_equals", "c-name", value="Asha")]


async def wait_mode(srv: BrainServer, mode: ActingMode) -> None:
    for _ in range(100):
        if srv.acting_mode == mode:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"mode stayed {srv.acting_mode}")


async def test_mode_state_sets_the_servers_mode(voxos_home: Path) -> None:
    app = form_app()
    app.mode = "guide"
    async with serve_app(voxos_home, app) as srv:
        await wait_mode(srv, ActingMode.guide)
        assert srv.show_only and not srv.drive_allowed


async def test_no_mode_state_means_background(voxos_home: Path) -> None:
    async with serve_app(voxos_home, form_app()) as srv:
        assert srv.acting_mode == ActingMode.background and not srv.show_only


async def test_guide_shows_each_step_and_never_executes(voxos_home: Path) -> None:
    app = form_app()
    app.mode = "guide"
    llm = ScriptedLLM([reply(steps=[SET_NAME, SAVE], finished=True, goal_check=DONE)])
    async with serve_app(voxos_home, app) as srv:
        await wait_mode(srv, ActingMode.guide)
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha and save")
    assert res.status == TaskStatus.done and res.outcome == "guided", res.message
    assert app.acts == [], "Guide never sends act.execute"
    assert [p["label"] for p in app.previews] == [f"Step 1: {SET_NAME['goal']}", f"Step 2: {SAVE['goal']}"]
    assert app.previews[0]["target_frame"] is not None, "the step's target is outlined"
    assert "I didn't touch anything" in res.message and "1. " in res.message and "2. " in res.message
    assert app.find("name").value == ""  # type: ignore[union-attr]
    assert res.planner_calls == 1


async def test_dry_run_says_would_and_plans_only_this_screen(voxos_home: Path) -> None:
    app = form_app()
    app.mode = "dry_run"
    llm = ScriptedLLM([reply(steps=[SET_NAME], finished=False)])  # more screens to come
    async with serve_app(voxos_home, app) as srv:
        await wait_mode(srv, ActingMode.dry_run)
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.outcome == "dry_run" and app.acts == []
    assert app.previews[0]["label"].startswith("Would: ")
    assert res.message.startswith("Dry run, nothing was done.") and "plan the rest then" in res.message


async def test_show_only_fast_path_is_described_never_run(voxos_home: Path) -> None:
    app = form_app()
    app.mode = "dry_run"
    app.fast = lambda p: {"command_id": p["command_id"], **handled()}
    llm = ScriptedLLM([])
    async with serve_app(voxos_home, app) as srv:
        await wait_mode(srv, ActingMode.dry_run)
        r, _ = runner(srv, llm)
        res = await r.run("WhatsApp kholo")
    assert len(app.fast_runs) == 1 and app.fast_runs[0]["dry_run"] is True, "compiled, never run"
    assert res.status == TaskStatus.done and res.outcome == "dry_run"
    assert "app open" in res.message and "WhatsApp" in res.message and llm.prompts == []


async def test_show_only_skips_the_spoken_requests_confirmation(voxos_home: Path) -> None:
    app = form_app()
    app.mode = "guide"
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME, SAVE], finished=True, goal_check=DONE, requests=["fill", "save"])]
    )
    async with serve_app(voxos_home, app) as srv:
        await wait_mode(srv, ActingMode.guide)
        r, conv = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha and save it", spoken=True)
    assert res.outcome == "guided" and [k for k, _ in conv.asked] == [], (
        "nothing will be done: nothing to confirm"
    )


async def run_refused(voxos_home: Path, code: str) -> Any:
    app = form_app()
    app.refuse_code = code
    llm = ScriptedLLM([reply(steps=[SET_NAME], goal_check=NAMED), reply(steps=[SET_NAME], goal_check=NAMED)])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    return res, app, llm


async def test_a_mode_refusal_from_the_app_stops_without_replanning(voxos_home: Path) -> None:
    # The brain still thinks it may act (no mode.state yet), the app is in Guide: the app's word wins.
    res, app, llm = await run_refused(voxos_home, "mode_refused")
    assert res.status == TaskStatus.cancelled and len(app.acts) == 1 and len(llm.prompts) == 1
    assert "refused by the app (mode_refused)" in res.message


async def test_another_acting_voxos_stops_the_task(voxos_home: Path) -> None:
    res, app, llm = await run_refused(voxos_home, "busy")
    assert res.status == TaskStatus.cancelled and len(app.acts) == 1 and len(llm.prompts) == 1


async def test_a_dry_run_answer_from_the_app_stops_too(voxos_home: Path) -> None:
    res, app, _ = await run_refused(voxos_home, "dry_run")
    assert res.status == TaskStatus.cancelled and len(app.acts) == 1
