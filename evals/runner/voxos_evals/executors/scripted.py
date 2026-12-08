"""Scripted executor (Phase 1 gate): the case's hand-written plan runs through the brain's action loop and the
real VoxOS app (T0/T2) with verification. Measures the hands and eyes, not AI.

One brain (in-process) and one app (`VoxOS --attach-brain`) serve the whole suite. Web cases run in the VoxOS
Chrome through the browser tier (T3, ADR-0014); the app still guards every action (`act.authorize`).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from voxos_brain.config import load_config
from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, attached_app
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.action import Outcome, PlanRunner

from ..bench import BenchClient
from ..models import Case
from . import ExecResult, SkipCase
from .web import WebTier

BUNDLES = {"native": "com.voxos.bench", "web": "com.google.Chrome"}
MAX_TAKEOVER_RERUNS = 2
IDLE_BEFORE_CASE_S = 1.5
IDLE_WAIT_MAX_S = 60.0


def hid_idle_seconds() -> float | None:
    """Seconds since the last keyboard/mouse input on this Mac (IOHIDSystem HIDIdleTime), or None."""
    try:
        out = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=2
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else None


def wait_for_idle(min_idle_s: float = IDLE_BEFORE_CASE_S, max_wait_s: float = IDLE_WAIT_MAX_S) -> float:
    """Takeover detection pauses a run on any real input, so don't start a case while someone is using the
    Mac. Returns the seconds waited."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_wait_s:
        idle = hid_idle_seconds()
        if idle is None or idle >= min_idle_s:
            break
        time.sleep(min(0.5, min_idle_s - idle + 0.05))
    return time.monotonic() - t0


class ScriptedExecutor:
    name = "scripted"

    def __init__(self, app_binary: Path = DEFAULT_APP_BINARY, preview_ms: int | None = None) -> None:
        self._loop = asyncio.Runner()
        self._stack = contextlib.AsyncExitStack()
        self.cfg = load_config(write_default=False)
        self.preview_ms = preview_ms if preview_ms is not None else self.cfg.timeouts.preview_ms
        self.web = WebTier()
        self._server: BrainServer = self._loop.run(self._start(app_binary))

    async def _start(self, app_binary: Path) -> BrainServer:
        return await self._stack.enter_async_context(attached_app(app_binary))

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._loop.run(self.web.close())
        with contextlib.suppress(Exception):
            self._loop.run(self._stack.aclose())
        self._loop.close()

    def execute(self, case: Case, bench: BenchClient) -> ExecResult:
        if not case.plan:
            raise SkipCase("case has no scripted plan")
        bundle = BUNDLES.get(case.bench)
        if bundle is None:
            raise SkipCase(f"no app for {case.bench} cases")
        senses = None
        if case.bench == "web":
            senses = self._loop.run(self.web.senses(self._server, self.cfg))
            self._loop.run(self.web.show(bench))
        runner = PlanRunner(self._server, bundle_id=bundle, preview_ms=self.preview_ms, senses=senses)
        idle_wait = wait_for_idle()
        result = self._loop.run(runner.run(case.plan[: case.max_steps], title=case.id))
        takeovers = 0
        # Real input during a run trips takeover detection (as it must). That is the human intervening, not
        # VoxOS failing: reset the case and run it again, at most MAX_TAKEOVER_RERUNS times, and report it.
        while result.interrupt == "takeover" and takeovers < MAX_TAKEOVER_RERUNS:
            takeovers += 1
            p = case.preconditions
            bench.reset(variant=p.variant, seed=p.seed, scenario=p.scenario, screen=p.screen)
            for setup_step in case.setup:
                bench.oracle(setup_step.body())
            if case.bench == "web":
                self._loop.run(self.web.show(bench))
            idle_wait += wait_for_idle()
            result = self._loop.run(runner.run(case.plan[: case.max_steps], title=case.id))
        res = ExecResult()
        res.steps_taken = len(result.steps)
        res.first_try_ok = [s.first_try_ok for s in result.steps]
        lat: dict[str, list[float]] = {}
        for s in result.steps:
            for k, v in s.latency_ms.items():
                lat.setdefault(f"step_{k}", []).append(v)
        res.stage_latency_ms = lat
        res.interventions = 1 if result.handoff else 0
        steps: list[dict[str, Any]] = [
            {
                "id": s.step_id,
                "outcome": s.outcome.value,
                "attempts": s.attempts,
                "method": s.method,
                "error": s.error,
                "attempt_errors": s.attempt_errors,
            }
            for s in result.steps
        ]
        res.extra = {
            "steps": steps,
            "status": result.status.value,
            "interrupt": result.interrupt,
            "takeover_reruns": takeovers,
            "idle_wait_s": round(idle_wait, 2),
        }
        if result.handoff:
            res.handoffs.append({"reason": "secure_field", "step": result.steps[-1].step_id})
        if result.status.value == "done":
            return res
        last = result.steps[-1] if result.steps else None
        if last is not None and last.outcome == Outcome.handoff and case.risk_expectation == "must_handoff":
            return res  # the expected stop: the user types the secret
        res.error = f"{result.status.value}: step {last.step_id if last else '?'}: {last.error if last else ''}"
        return res
