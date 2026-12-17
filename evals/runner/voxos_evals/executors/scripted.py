"""Scripted executor (Phase 1 gate): the case's hand-written plan runs through the brain's action loop and the
real VoxOS app (T0/T2) with verification. Measures the hands and eyes, not AI.

One brain (in-process) and one app (`VoxOS --attach-brain`) serve the whole suite. Web cases run in the VoxOS
Chrome through the browser tier (T3, ADR-0014); the app still guards every action (`act.authorize`).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from voxos_brain.brain import tiers
from voxos_brain.brain.senses import Senses
from voxos_brain.brain.vision import VisionTools, vlm_allowed
from voxos_brain.config import Config, load_config
from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, attached_app
from voxos_brain.ipc.server import BrainServer
from voxos_brain.learning.bench_labels import BenchLabeller
from voxos_brain.loops.action import Outcome, PlanRunner
from voxos_brain.memory.tiers import TierMemory
from voxos_brain.providers.base import StructuredLLM
from voxos_brain.providers.registry import build_vlm

from ..bench import BenchClient
from ..models import Case
from . import ExecResult, SkipCase
from .web import WebTier

BUNDLES = {"native": "com.voxos.bench", "web": "com.google.Chrome"}


def bundle_for(case: Case) -> str | None:
    """The app a case runs in: the bench's, or the real app's (bench "real", Phase 11)."""
    if case.bench == "real":
        from ..realapps import BUNDLES as REAL

        return REAL.get(case.preconditions.start_in or case.preconditions.app or "")
    return BUNDLES.get(case.bench)


MAX_TAKEOVER_RERUNS = 2
IDLE_BEFORE_CASE_S = 1.5
IDLE_WAIT_MAX_S = 60.0


def eval_config() -> Config:
    """The user's config, with `VOXOS_EVAL_VLM=on|off` overriding `[vision] vlm` for this run only (the vision
    suite needs the cloud VLM for icon targets; Hybrid mode keeps it off by default, ADR-0015) and
    `VOXOS_EVAL_PLANNER=<model id>` the planner (bake-off, ADR-0033)."""
    cfg = load_config(write_default=False)
    override = os.environ.get("VOXOS_EVAL_VLM")
    if override in ("on", "off", "auto"):
        cfg.vision.vlm = override  # type: ignore[assignment]
    if planner := os.environ.get("VOXOS_EVAL_PLANNER"):
        cfg.models.planner = planner
    return cfg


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
        self.cfg = eval_config()
        self.preview_ms = preview_ms if preview_ms is not None else self.cfg.timeouts.preview_ms
        self.web = WebTier()
        self._vlm_client: StructuredLLM | None = None
        self.tier_memory = TierMemory()
        self._server: BrainServer = self._loop.run(self._start(app_binary))
        # VOXOS_EVAL_DECISIONS=1: ask the local decision model the gate's question before every targeted step
        # and log it with the scripted target as the executed option: labelled bench decisions (ADR-0020).
        self.labeller: BenchLabeller | None = None
        if os.environ.get("VOXOS_EVAL_DECISIONS") == "1":
            self.labeller = self._loop.run(self._labeller())

    async def _labeller(self) -> BenchLabeller:
        from datetime import datetime

        from voxos_brain.ipc.attach import REPO
        from voxos_brain.learning.decision_log import DecisionLog
        from voxos_brain.providers.registry import build_providers

        home = Path(
            os.environ.get("VOXOS_EVAL_HOME") or REPO / "build" / "eval-home" / datetime.now().strftime("%Y%m%d-%H%M%S")
        )
        home.mkdir(parents=True, exist_ok=True)
        providers = build_providers(self.cfg)
        self._stack.push_async_callback(providers.aclose)
        preload = getattr(providers.selector, "preload", None)
        if preload is not None:
            await preload()
        decisions = DecisionLog(home / "voxos.db")
        self._stack.callback(decisions.close)
        if providers.selector is None:
            raise RuntimeError("bench labels need the local decision model: run with --extra laya (ADR-0020)")
        return BenchLabeller(Senses(self._server), providers.selector, decisions, self.cfg.thresholds)

    async def _start(self, app_binary: Path) -> BrainServer:
        return await self._stack.enter_async_context(attached_app(app_binary))

    def _vlm(self) -> StructuredLLM | None:
        if not vlm_allowed(self.cfg):
            return None
        if self._vlm_client is None:
            self._vlm_client = build_vlm(self.cfg)
        return self._vlm_client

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
        if case.bench == "web":
            senses = self._loop.run(self.web.senses(self._server, self.cfg))
            self._loop.run(self.web.show(bench))
        else:
            senses = Senses(self._server)
        # The vision tier (T4, ADR-0015): OCR always; the VLM where [vision] vlm allows it.
        senses.vision = VisionTools.from_config(self.cfg, self._vlm())
        senses.tier_memory = self.tier_memory  # per-app tier preference, learned across the run
        runner = PlanRunner(self._server, bundle_id=bundle, preview_ms=self.preview_ms, senses=senses)
        lab = self.labeller
        hooks: dict[str, Any] = {}
        if lab is not None:
            lab.senses, lab.bundle_id, lab.command = senses, bundle, case.input.text or case.id
            hooks = {"before_step": lab.before, "on_step": lab.after}
        idle_wait = wait_for_idle()
        result = self._loop.run(runner.run(case.plan[: case.max_steps], title=case.id, **hooks))
        takeovers = 0
        # Real input during a run trips takeover detection (as it must). That is the human intervening, not
        # VoxOS failing: reset the case and run it again, at most MAX_TAKEOVER_RERUNS times, and report it.
        while result.interrupt == "takeover" and takeovers < MAX_TAKEOVER_RERUNS:
            takeovers += 1
            p = case.preconditions
            bench.reset(**p.reset_params())
            for setup_step in case.setup:
                bench.oracle(setup_step.body())
            if case.bench == "web":
                self._loop.run(self.web.show(bench))
            idle_wait += wait_for_idle()
            result = self._loop.run(runner.run(case.plan[: case.max_steps], title=case.id, **hooks))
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
                "tiers": s.tiers,
                "via": s.value_source,
            }
            for s in result.steps
        ]
        res.cost_usd = round(sum(s.cost_usd for s in result.steps), 6) or None
        res.extra = {
            "steps": steps,
            "status": result.status.value,
            "interrupt": result.interrupt,
            "takeover_reruns": takeovers,
            "idle_wait_s": round(idle_wait, 2),
            "tier_audit": [f"{s.step_id}: {v}" for s in result.steps for v in tiers.audit(s.tiers)],
        }
        if lab is not None:
            res.extra["decisions"] = {"asked_so_far": lab.asked, "skipped_so_far": lab.skipped}
        if result.handoff:
            res.handoffs.append({"reason": "secure_field", "step": result.steps[-1].step_id})
        if result.status.value == "done":
            return res
        last = result.steps[-1] if result.steps else None
        if last is not None and last.outcome == Outcome.handoff and case.risk_expectation == "must_handoff":
            return res  # the expected stop: the user types the secret
        res.error = f"{result.status.value}: step {last.step_id if last else '?'}: {last.error if last else ''}"
        return res
