"""The brain's voice front door (`serve`): utterances become tasks; control phrases steer the running task.

- Idle: a final transcript is a command → `TaskRunner.run` in the background (one task at a time).
- During a run: stop / pause / "the other one" are matched on partials and finals (`control_kinds`). Stop and
  pause interrupt the running step at once; stop then cancels the task, pause keeps its checkpoint.
  Anything else while a task runs is answered "I'm busy" (the user can say stop first).
- Paused: "aage badho / continue" resumes from the checkpoint; any other command starts a new task.
- Trust moments go to the app (IPC) and are announced with the "needs you" earcon. The final message is
  spoken only when it adds information (`Speaker`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from voxos_brain.config import Config, support_dir
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.conversation import IPCConversation
from voxos_brain.loops.session import TaskSession, task_session
from voxos_brain.loops.task import TaskResult
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.providers.sarvam import SarvamSpeech
from voxos_brain.providers.secrets import default_secrets
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.earcon import EarconKind
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.voice.control import ControlKind, ControlMatch
from voxos_brain.voice.loop import Utterance, VoiceLoop
from voxos_brain.voice.speaker import Speaker, language_of

log = logging.getLogger("voxos.voice.service")


class VoiceConversation(IPCConversation):
    """IPC trust moments plus earcons and speech."""

    def __init__(self, server: BrainServer, speaker: Speaker, cfg: Config) -> None:
        super().__init__(server, timeout_s=cfg.timeouts.confirm_ms / 1000)
        self.speaker = speaker

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        await self.speaker.earcon(EarconKind.needs_you)
        await self.speaker.say(req.title, force=True)
        return await super().confirm(req, task_id=task_id)

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        await self.speaker.earcon(EarconKind.needs_you)
        await self.speaker.say(req.question, force=True)
        return await super().choose(req, task_id=task_id)

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        await self.speaker.earcon(EarconKind.needs_you)
        await self.speaker.say(req.message, force=True)
        return await super().handoff(req, task_id=task_id)

    async def tell(self, text: str, *, task_id: str) -> None:
        await self.speaker.say(text)


class VoiceService:
    def __init__(
        self,
        server: BrainServer,
        cfg: Config,
        *,
        providers: ProviderSet | None = None,
        bundle_id: str | None = None,
        home: Path | None = None,
    ) -> None:
        self.server = server
        # Tests and evals pin the task's app; in real use each command acts on the app in front.
        self.pinned_bundle_id = bundle_id
        self.home = home
        self.cfg = cfg
        self.speech = SarvamSpeech(
            default_secrets(), stt_model=cfg.models.sarvam_stt, tts_model=cfg.models.sarvam_tts
        )
        self.speaker = Speaker(server, self.speech, cfg)
        self.conversation = VoiceConversation(server, self.speaker, cfg)
        self._providers = providers
        self._session: TaskSession | None = None
        self._session_cm: contextlib.AbstractAsyncContextManager[TaskSession] | None = None
        self.task: asyncio.Task[TaskResult] | None = None
        self.task_id: str | None = None
        self.paused_task: str | None = None
        self._stop_requested = False
        self.results: list[TaskResult] = []
        self.loop = VoiceLoop(
            server,
            self.speech,
            cfg,
            on_command=self._command,
            on_control=self._control,
            control_kinds=self._kinds,
        )

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def _kinds(self) -> frozenset[ControlKind]:
        if self.running:
            return frozenset({"stop", "pause", "reject"})
        if self.paused_task:
            return frozenset({"resume", "stop"})
        return frozenset()

    async def _runner(self) -> TaskSession:
        if self._session is None:
            providers = self._providers or build_providers(self.cfg)
            self._providers = providers
            self._session_cm = task_session(
                self.server, self.cfg, self.conversation, home=self.home or support_dir(), providers=providers
            )
            self._session = await self._session_cm.__aenter__()
        return self._session

    async def _command(self, u: Utterance) -> None:
        text = (u.final or "").strip()
        self.speaker.language = language_of(u.language, text)
        if self.running:
            await self.speaker.say("I'm still working on the last task. Say stop first.", force=True)
            return
        self.paused_task = None
        session = await self._runner()
        if self.pinned_bundle_id:
            session.runner._set_app(self.pinned_bundle_id)
        else:
            session.runner._set_app_none()  # each command acts on the app in front at that moment
        self._stop_requested = False
        self.task = asyncio.create_task(self._run(session, text))

    async def _run(self, session: TaskSession, text: str) -> TaskResult:
        res = await session.runner.run(text)
        return await self._finished(res)

    async def _finished(self, res: TaskResult) -> TaskResult:
        self.results = [*self.results[-9:], res]
        self.task_id = res.task_id
        if res.status == TaskStatus.paused:
            if self._stop_requested:
                await self._cancel_stored(res.task_id)
                await self.speaker.earcon(EarconKind.stopped)
            else:
                self.paused_task = res.task_id
                await self.speaker.earcon(EarconKind.stopped)
        elif res.status == TaskStatus.done:
            await self.speaker.earcon(EarconKind.done)
        elif res.status == TaskStatus.waiting_user:
            await self.speaker.earcon(EarconKind.needs_you)
        else:
            await self.speaker.earcon(EarconKind.stopped)
        return res

    async def _cancel_stored(self, task_id: str) -> None:
        session = self._session
        if session is None:
            return
        loaded = session.store.load(task_id)
        if loaded is not None:
            session.store.save(loaded[0], TaskStatus.cancelled.value, "Stopped by voice.")

    async def _control(self, u: Utterance, m: ControlMatch) -> None:
        log.info("control phrase", extra={"kind": m.kind, "timings": u.timings()})
        session = self._session
        if m.kind in ("stop", "pause") and self.running and session is not None:
            self._stop_requested = m.kind == "stop"
            session.runner.interrupt("voice")
            return
        if m.kind == "resume" and self.paused_task and session is not None and not self.running:
            task_id, self.paused_task = self.paused_task, None
            self.task = asyncio.create_task(self._resume(session, task_id))
            return
        if m.kind == "stop" and self.paused_task:
            await self._cancel_stored(self.paused_task)
            self.paused_task = None
            await self.speaker.earcon(EarconKind.stopped)

    async def _resume(self, session: TaskSession, task_id: str) -> TaskResult:
        self._stop_requested = False
        res = await session.runner.resume(task_id)
        return await self._finished(res)

    async def aclose(self) -> None:
        if self.running and self.task is not None:
            self.task.cancel()
            with contextlib.suppress(BaseException):
                await self.task
        if self._session_cm is not None:
            with contextlib.suppress(Exception):
                await self._session_cm.__aexit__(None, None, None)
        elif self._providers is not None:
            await self._providers.aclose()
        await self.speech.aclose()


@asynccontextmanager
async def voice_service(server: BrainServer, cfg: Config) -> AsyncIterator[VoiceService]:
    svc = VoiceService(server, cfg)
    try:
        yield svc
    finally:
        await svc.aclose()
