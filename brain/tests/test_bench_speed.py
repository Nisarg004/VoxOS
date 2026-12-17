"""Offline speed benchmark of the streamed planner (ADR-0032, MIGRATE A12). Opt-in: `VOXOS_BENCH=1`.

The real TaskRunner, gates, IPC and a fake app; the model is a stand-in that streams the reply at stated
speeds (SIMULATED: first token after FIRST_S, then CHARS_PER_S). It measures, per run, the time from the
command to the first action reaching the app and to done, with the streamed planner off and on. Raw runs go
to `benchmarks/streamed_planner.json` (commit it with the code it measured). Free: no network, no credit.

    cd brain && VOXOS_BENCH=1 uv run pytest -q -s tests/test_bench_speed.py
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.config import Budgets, Config, Flags, Timeouts

from .fakes import StreamingScriptedLLM, check, reply, serve_app, step
from .test_task_loop import SET_NAME, form_app, laya_agrees, runner

pytestmark = pytest.mark.skipif(os.environ.get("VOXOS_BENCH") != "1", reason="benchmark: VOXOS_BENCH=1")

RUNS = 10
FIRST_S = 1.2  # stand-in time to first token (S19 measured Sonnet planner calls of 2.4-6 s in total)
CHARS_PER_S = 300  # stand-in output speed
CHUNK = 12
SAVE = step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")
PLAN = reply(steps=[SET_NAME, SAVE], goal_check=[check("element_exists", text="Saved:")])
OUT = Path(__file__).resolve().parents[2] / "benchmarks" / "streamed_planner.json"


async def one(home: Path, on: bool) -> dict[str, float]:
    app = form_app()
    first: list[float] = []
    real = app.act

    def act(p: dict[str, Any]) -> dict[str, Any]:
        if not first:
            first.append(time.monotonic())
        return real(p)

    app.act = act  # type: ignore[method-assign]
    llm = StreamingScriptedLLM([PLAN], chunk=CHUNK, delay_s=CHUNK / CHARS_PER_S, first_s=FIRST_S)
    if not on:
        # The plain call takes as long as the whole stream would.
        total = FIRST_S + len(json.dumps(PLAN)) / CHARS_PER_S
        real_complete = llm.complete_json

        async def slow_complete(*a: Any, **k: Any) -> Any:
            import asyncio

            await asyncio.sleep(total)
            return await real_complete(*a, **k)

        llm.complete_json = slow_complete  # type: ignore[method-assign]
    config = Config(timeouts=Timeouts(preview_ms=1), budgets=Budgets(), flags=Flags(streamed_planner=on))
    async with serve_app(home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_agrees(), config=config)
        t0 = time.monotonic()
        res = await r.run("Fill name Asha and save")
        done = time.monotonic()
    assert res.status.value == "done", res.message
    return {"first_action_ms": (first[0] - t0) * 1000, "done_ms": (done - t0) * 1000}


async def test_streamed_planner_speed(voxos_home: Path) -> None:
    runs: dict[str, list[dict[str, float]]] = {"off": [], "on": []}
    for i in range(RUNS):
        for mode in ("off", "on"):
            runs[mode].append(await one(voxos_home / f"{mode}{i}", mode == "on"))

    def p50(mode: str, key: str) -> float:
        return round(statistics.median(r[key] for r in runs[mode]), 1)

    summary = {m: {k: p50(m, k) for k in ("first_action_ms", "done_ms")} for m in runs}
    commit = subprocess.run(  # noqa: ASYNC221 - once, after the timed runs
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "what": "streamed planner off vs on, real TaskRunner + fake app, SIMULATED model speed",
                "model_stand_in": {
                    "first_token_s": FIRST_S,
                    "chars_per_s": CHARS_PER_S,
                    "reply_chars": len(json.dumps(PLAN)),
                },
                "runs_per_mode": RUNS,
                "machine": f"{platform.machine()} macOS {platform.mac_ver()[0]}",
                "git": commit,
                "p50": summary,
                "runs": runs,
            },
            indent=1,
        )
        + "\n"
    )
    print(json.dumps(summary))
    assert summary["on"]["first_action_ms"] < summary["off"]["first_action_ms"]
