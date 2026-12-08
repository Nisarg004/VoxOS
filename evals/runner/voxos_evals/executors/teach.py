"""Teach executor (Phase 6, ADR-0016): teach a task by demonstration, validate it, replay it with new values.

Per case, through the real app (`VoxOS --attach-brain`) on bench-native:
1. start a teach session (the app's recorder), demonstrate the task like a person (`demonstrator`), narrate,
   stop; 2. compile → review (accepted as compiled) → the "put it back" question resets the bench → the
   validation run in watch mode (the simulated user says yes to every step); 3. reset the bench and replay the
   now-active skill with the case's new parameter values. Only the replay is judged (the bench record is reset
   before it); the case fails if the skill didn't become active or the parameters aren't the expected ones.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from voxos_brain.brain import tiers
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent
from voxos_brain.skills.replay import SkillReplayer
from voxos_brain.skills.store import SkillStore
from voxos_brain.skills.teach import READY_PREFIX, AcceptingReviewer, Teacher, TeachSession

from ..bench import BenchClient
from ..demonstrator import DemoError, Demonstrator
from ..models import Case
from . import ExecResult, SkipCase
from .scripted import BUNDLES, ScriptedExecutor, wait_for_idle


class _SimUser:
    """Says yes; at "put the app back" it resets the bench to the case's start (as the user would)."""

    def __init__(self, reset: Any) -> None:
        self.reset = reset
        self.confirms: list[ConfirmRequest] = []

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        self.confirms.append(req)
        if req.request_id.startswith(READY_PREFIX):
            self.reset()
            await asyncio.sleep(0.8)  # the bench redraws
        return True

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        return None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        return False

    async def tell(self, text: str, *, task_id: str) -> None:
        pass


class TeachExecutor(ScriptedExecutor):
    name = "teach"

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self._tmp = tempfile.TemporaryDirectory(prefix="voxos-teach-")
        self.store = SkillStore(Path(self._tmp.name) / "skills")
        self._session: TeachSession | None = None
        self._server.on("teach.event", self._on_event)

    async def _on_event(self, msg: Message, conn: object) -> None:
        if self._session is not None and isinstance(msg.payload, TeachEvent):
            self._session.on_event(msg.payload)

    def close(self) -> None:
        super().close()
        self._tmp.cleanup()

    def execute(self, case: Case, bench: BenchClient) -> ExecResult:
        if case.teach is None:
            raise SkipCase("case has no teach spec")
        bundle = BUNDLES.get(case.bench)
        if case.bench != "native" or bundle is None:
            raise SkipCase("teach cases run on bench-native (web teaching comes later)")
        return self._loop.run(self._execute(case, bench, bundle))

    async def _execute(self, case: Case, bench: BenchClient, bundle: str) -> ExecResult:
        assert case.teach is not None
        res = ExecResult()
        senses = Senses(self._server)

        def reset() -> None:
            p = case.preconditions
            bench.reset(variant=p.variant, seed=p.seed, scenario=p.scenario, screen=p.screen)
            for s in case.setup:
                bench.oracle(s.body())

        # 1. Teach.
        idle_wait = wait_for_idle()
        session = TeachSession(self._server)
        self._session = session
        t0 = time.perf_counter()
        try:
            await session.start(bundle)
            demo = Demonstrator(senses, bundle, lambda text: session.add_narration(text))
            for step in case.teach.demo:
                await demo.do(step)
        except DemoError as e:
            res.error = f"demonstration failed: {e}"
            await session.stop(drain_s=0)
            return res
        finally:
            rec = await session.stop()
            self._session = None
        teach_ms = (time.perf_counter() - t0) * 1000

        # 2. Compile → review → validation run.
        user = _SimUser(reset)
        teacher = Teacher(
            self._server, self.store, user, AcceptingReviewer(), senses=senses, preview_ms=self.preview_ms
        )
        t1 = time.perf_counter()
        out = await teacher.finish(rec, title=case.teach.title)
        validate_ms = (time.perf_counter() - t1) * 1000
        skill = out.skill
        res.extra = {
            "teach": {
                "events": [e.kind.value for e in rec.events],
                # The raw recording (bench test data only; secure fields never carry values).
                "recording": [e.model_dump(mode="json", exclude_none=True) for e in rec.events],
                "narration": len(rec.narration),
                "status": out.status,
                "message": out.message,
                "warnings": out.warnings,
                "step_warnings": out.compiled.step_warnings if out.compiled else {},
                "steps": [
                    {"id": s.id, "goal": s.goal, "action": s.action.type.value, "post": s.postcondition.type.value}
                    for s in (skill.steps if skill else [])
                ],
                "params": {p.name: p.example for p in (skill.params if skill else [])},
                "demo_ms": round(teach_ms),
                "validate_ms": round(validate_ms),
                "idle_wait_s": round(idle_wait, 2),
            }
        }
        if skill is None or out.status != "active":
            res.error = f"skill not active after validation: {out.status}: {out.message}"
            return res
        # The case names replay values by element id; find the parameter the compiler made for each.
        by_id: dict[str, str] = {}
        for st in skill.steps:
            t = st.action.target.fingerprint if st.action.target is not None else None
            m = re.fullmatch(r"\{([a-z][a-z0-9_]*)\}", st.action.value or "")
            if t is not None and t.identifier and m:
                by_id[t.identifier] = m.group(1)
        missing = sorted(set(case.teach.params) - set(by_id))
        extra = sorted({p.name for p in skill.params} - {by_id[i] for i in case.teach.params if i in by_id})
        if missing or extra:
            res.error = f"parameters: not detected for {missing}, unexpected {extra}"
            return res
        values = {by_id[i]: v for i, v in case.teach.params.items()}

        # 3. Replay with new values on a fresh bench (judged).
        reset()
        await asyncio.sleep(0.8)
        wait_for_idle()
        replayer = SkillReplayer(self._server, user, senses=senses, preview_ms=self.preview_ms)
        r = await replayer.run(skill, values)
        res.steps_taken = len(r.steps)
        res.first_try_ok = [s.first_try_ok for s in r.steps]
        lat: dict[str, list[float]] = {"replay_total": [r.latency_ms]}
        for s in r.steps:
            for k, v in s.latency_ms.items():
                lat.setdefault(f"step_{k}", []).append(v)
        res.stage_latency_ms = lat
        res.extra["replay"] = {
            "status": r.status.value,
            "error": r.error,
            "interrupt": r.interrupt,
            "latency_ms": round(r.latency_ms),
            "steps": [
                {
                    "id": s.step_id,
                    "outcome": s.outcome.value,
                    "attempts": s.attempts,
                    "error": s.error,
                    "tiers": s.tiers,
                }
                for s in r.steps
            ],
            "tier_audit": [f"{s.step_id}: {v}" for s in r.steps for v in tiers.audit(s.tiers)],
        }
        if not r.ok:
            res.error = f"replay {r.status.value}: {r.error}"
        return res
