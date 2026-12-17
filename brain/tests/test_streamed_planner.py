"""Streamed planner (ADR-0032): a safe first step starts while the plan is still being written, through the
real TaskRunner, gates and a fake app. The flag is off by default; these runs turn it on."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from voxos_brain.config import Budgets, Config, Flags, Timeouts
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

from .fakes import ScreenApp, StreamingScriptedLLM, check, reply, serve_app, step
from .test_task_loop import SET_NAME, form_app, laya_agrees, runner

SAVE = step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")
DONE = [check("element_exists", text="Saved:")]
NAMED = [check("element_value_equals", "c-name", value="Asha")]


def cfg(on: bool = True) -> Config:
    return Config(timeouts=Timeouts(preview_ms=1), budgets=Budgets(), flags=Flags(streamed_planner=on))


def timed(app: ScreenApp) -> list[tuple[float, str]]:
    """Records when each act reached the app."""
    log: list[tuple[float, str]] = []
    real = app.act

    def act(p: dict[str, Any]) -> dict[str, Any]:
        log.append((time.monotonic(), p["action"]["type"]))
        return real(p)

    app.act = act  # type: ignore[method-assign]
    return log


async def run(
    voxos_home: Path,
    llm: StreamingScriptedLLM,
    *,
    on: bool = True,
    spoken: bool = False,
    text: str = "Fill and save",
) -> tuple[Any, ScreenApp, list[tuple[float, str]]]:
    app = form_app()
    acts = timed(app)
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_agrees(), config=cfg(on))
        res = await r.run(text, spoken=spoken)
    return res, app, acts


async def test_a_safe_first_step_starts_before_the_plan_ends_and_runs_once(voxos_home: Path) -> None:
    # A long tail after step 0 (a slow model): the field is set while the rest is still being written.
    llm = StreamingScriptedLLM([reply(steps=[SET_NAME, SAVE], goal_check=DONE)], chunk=16, delay_s=0.02)
    res, app, acts = await run(voxos_home, llm)
    assert res.status == TaskStatus.done, res.message
    assert [a for _, a in acts] == ["set_value", "click"], "each step exactly once, in order"
    assert acts[0][0] < llm.stream_ended[0], "set_value reached the app before the reply ended"
    assert app.find("name").value == "Asha"  # type: ignore[union-attr]
    assert res.planner_calls == 1


async def test_a_press_first_never_starts_early(voxos_home: Path) -> None:
    llm = StreamingScriptedLLM([reply(steps=[SAVE, SET_NAME], goal_check=NAMED)], chunk=16, delay_s=0.02)
    _res, _app, acts = await run(voxos_home, llm)
    assert acts and acts[0][1] == "click" and acts[0][0] > llm.stream_ended[0]


async def test_a_single_step_plan_waits_for_the_whole_reply(voxos_home: Path) -> None:
    # Step 0 is the last step: never handed over before the reply (and its goal_check) is complete.
    llm = StreamingScriptedLLM([reply(steps=[SET_NAME], goal_check=NAMED)], chunk=16, delay_s=0.02)
    _res, _app, acts = await run(voxos_home, llm)
    assert acts[0][0] > llm.stream_ended[0]


async def test_spoken_commands_and_the_flag_off_never_start_early(voxos_home: Path) -> None:
    llm = StreamingScriptedLLM([reply(steps=[SET_NAME, SAVE], goal_check=DONE)], chunk=16, delay_s=0.02)
    _res, _app, acts = await run(voxos_home, llm, spoken=True)
    assert llm.streams == 0 and acts[0][0] > 0  # spoken: the plain call
    off = StreamingScriptedLLM([reply(steps=[SET_NAME, SAVE], goal_check=DONE)])
    await run(voxos_home / "off", off, on=False)
    assert off.streams == 0


async def test_a_rejected_plan_after_an_early_step_replans_without_repeating_it(voxos_home: Path) -> None:
    # The first reply is invalid after its first step (a finished plan without goal_check): step 0 already
    # ran, so it is recorded and the next round plans on the new screen; set_value is never sent twice.
    bad = reply(steps=[SET_NAME, SAVE], finished=True, goal_check=[])
    good = reply(steps=[SAVE], goal_check=DONE)
    llm = StreamingScriptedLLM([bad, good], chunk=16, delay_s=0.01)
    res, _app, acts = await run(voxos_home, llm)
    assert res.status == TaskStatus.done, res.message
    assert [a for _, a in acts] == ["set_value", "click"]
    assert "Your last plan was rejected" in llm.prompts[1]
    assert "Asha" in llm.prompts[1] and "verified" in llm.prompts[1], "step 0 is in <done> of the next round"


async def test_a_stream_failure_after_an_early_step_stops_with_the_step_recorded(voxos_home: Path) -> None:
    partial = reply(steps=[SET_NAME, SAVE], goal_check=DONE)
    llm = StreamingScriptedLLM(
        [ProviderError("openrouter", ErrorKind.unavailable, "upstream died")],
        chunk=16,
        delay_s=0.01,
        fail_text=partial,
        fail_after=len(str(partial)) // 2 + 120,
    )
    res, _app, acts = await run(voxos_home, llm)
    assert [a for _, a in acts] == ["set_value"], (
        "the early step ran once; nothing was retried on stale context"
    )
    assert res.status == TaskStatus.failed and res.outcome == "cloud_failed"
    assert any(s.outcome.value == "verified" for s in res.steps)
