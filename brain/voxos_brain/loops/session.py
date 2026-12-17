"""Wiring for running tasks: providers + stores + task runner, and non-IPC conversations.

`task_session()` builds everything a `TaskRunner` needs from config (providers built at a task boundary, so
config and key changes apply to the next task; PRD §3.4) and closes it afterwards. Used by the CLI
(`python -m voxos_brain run/resume`), the eval `agent` executor and the live tests.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from voxos_brain.brain.planner import Planner
from voxos_brain.brain.risk import RiskGate
from voxos_brain.brain.senses import Senses
from voxos_brain.brain.vision import VisionTools
from voxos_brain.config import Config, support_dir
from voxos_brain.ipc.server import BrainServer
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.loops.conversation import Conversation
from voxos_brain.loops.task import TaskRunner
from voxos_brain.memory.app_notes import AppNotes
from voxos_brain.memory.entities import MemoryStore
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.memory.tiers import TierMemory
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.skills.invoke import SkillLibrary
from voxos_brain.skills.store import SkillStore
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.recorder import RunRecorder

log = logging.getLogger("voxos.loop.session")


@dataclass
class PolicyConversation:
    """Answers from a fixed policy (CLI `--yes`, evals). Records everything it was asked."""

    confirm_answer: bool = False
    handoff_answer: bool = False
    chooser: Callable[[ChoiceRequest], str | None] | None = None
    asked: list[tuple[str, object]] = field(default_factory=list)
    told: list[str] = field(default_factory=list)

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        self.asked.append(("confirm", req))
        return self.confirm_answer

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        self.asked.append(("choice", req))
        return self.chooser(req) if self.chooser else None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        self.asked.append(("handoff", req))
        return self.handoff_answer

    async def tell(self, text: str, *, task_id: str) -> None:
        self.told.append(text)


class TTYConversation:
    """Asks on the terminal (dev CLI). No answer within the timeout = cancel."""

    def __init__(self, timeout_s: float = 60.0) -> None:
        self.timeout_s = timeout_s

    async def _input(self, prompt: str) -> str | None:
        try:
            return (await asyncio.wait_for(asyncio.to_thread(input, prompt), self.timeout_s)).strip()
        except (TimeoutError, EOFError):
            return None

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        print(f"\n⚠️  {req.title}", file=sys.stderr)
        for f in req.readback:
            print(f"   {f.label}: {f.value}", file=sys.stderr)
        return (await self._input("   Do it? [y/N] ") or "").lower() in ("y", "yes", "haan", "ha")

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        print(f"\n❓ {req.question}", file=sys.stderr)
        for n, o in enumerate(req.options, 1):
            print(f"   {n}. {o.label}", file=sys.stderr)
        ans = await self._input("   Number: ")
        if ans and ans.isdigit() and 1 <= int(ans) <= len(req.options):
            return req.options[int(ans) - 1].id
        return None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        print(f"\n✋ {req.message}", file=sys.stderr)
        return (await self._input("   Done? [y/N] ") or "").lower() in ("y", "yes", "done", "haan")

    async def tell(self, text: str, *, task_id: str) -> None:
        print(f"\n💬 {text}", file=sys.stderr)


@dataclass
class TaskSession:
    runner: TaskRunner
    providers: ProviderSet
    store: TaskStore
    decisions: DecisionLog
    audit: AuditLog
    recorder: RunRecorder
    memory: MemoryStore


def _live_rollback(cfg: Config, home: Path, audit: AuditLog) -> None:
    """After each session's tasks: a promoted decision model that made live success drop is rolled back
    (ADR-0021). The next session builds its providers from the registry: the rollback applies from then."""
    from voxos_brain.learning.cycle import live_rollback
    from voxos_brain.learning.models import ModelRegistry

    try:
        reg = ModelRegistry.at(home, cfg.models.laya_checkpoint, audit=audit)
        live_rollback(
            reg,
            home / "tasks.db",
            min_tasks=cfg.learning.rollback_min_tasks,
            max_drop=cfg.learning.rollback_max_drop,
        )
    except Exception:
        log.exception("live rollback check failed")


@asynccontextmanager
async def task_session(
    server: BrainServer,
    cfg: Config,
    conversation: Conversation,
    *,
    bundle_id: str | None = None,
    home: Path | None = None,
    providers: ProviderSet | None = None,
    senses: Senses | None = None,
) -> AsyncIterator[TaskSession]:
    home = home or support_dir()
    own = providers is None
    providers = providers or build_providers(cfg, home=home)
    store = TaskStore(home / "tasks.db")
    decisions = DecisionLog(home / "voxos.db")
    audit = AuditLog(home / "audit.db")
    recorder = RunRecorder(server, cfg, home, audit)
    memory = MemoryStore(home / "memory.db")
    if cfg.laya.preload:
        for sel in (providers.selector, providers.shadow):
            preload = getattr(sel, "preload", None)
            if preload is None:
                continue
            try:
                await preload()
            except Exception as e:
                # A missing selector degrades to the second opinion (gates.py); the task still runs.
                log.warning("selector preload failed", extra={"error": type(e).__name__})
    # The vision tier (T4): on-device OCR; the VLM only where cloud vision is allowed ([vision] vlm).
    senses = senses or Senses(server)
    if senses.vision is None:
        senses.vision = VisionTools.from_config(cfg, providers.vlm)
    own_memory = senses.tier_memory is None
    if own_memory:
        senses.tier_memory = TierMemory(home / "tiers.db")
    runner = TaskRunner(
        server,
        cfg,
        planner=Planner(providers.planner, step_timeout_ms=cfg.timeouts.step_ms),
        selector=providers.selector,
        second_opinion=providers.second_opinion,
        conversation=conversation,
        store=store,
        decisions=decisions,
        bundle_id=bundle_id,
        risk_gate=RiskGate.load(home),
        senses=senses,
        skills=SkillLibrary(
            SkillStore(home / "skills"),
            providers.planner,
            min_score=cfg.thresholds.skill_reuse_similarity,
        ),
        audit=audit,
        recorder=recorder,
        memory=memory,
        shadow=providers.shadow,
        app_notes=AppNotes(home / "app_notes.json"),
    )
    runner.gate.background.spawn(providers.warm(), "warm cloud clients")  # ADR-0022
    try:
        yield TaskSession(runner, providers, store, decisions, audit, recorder, memory)
        await runner.drain()  # shadow answers are logged before the rollback check reads the log
        _live_rollback(cfg, home, audit)
    finally:
        await runner.drain()
        store.close()
        memory.close()
        decisions.close()
        audit.close()
        if own_memory and senses.tier_memory is not None:
            senses.tier_memory.close()
            senses.tier_memory = None
        if own:
            await providers.aclose()
