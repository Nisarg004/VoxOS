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
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.normalizer import normalize
from voxos_brain.brain.router import Intent, Router
from voxos_brain.config import Config, support_dir
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.conversation import IPCConversation
from voxos_brain.loops.session import TaskSession, task_session
from voxos_brain.loops.task import TaskResult
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.providers.sarvam import SarvamSpeech
from voxos_brain.providers.secrets import default_secrets
from voxos_brain.schemas.generated.common import Language
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceOption, ChoiceRequest
from voxos_brain.schemas.generated.ipc.command_text import CommandText
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.earcon import EarconKind
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.run_control import RunControl, RunControlAction
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_response import ResponseVia, UserResponse, UserResponseKind
from voxos_brain.skills.service import TeachService
from voxos_brain.voice.answers import choice_answer, confirm_answer, handoff_answer
from voxos_brain.voice.control import ControlKind, ControlMatch
from voxos_brain.voice.loop import Utterance, VoiceLoop
from voxos_brain.voice.speaker import Speaker, language_of

log = logging.getLogger("voxos.voice.service")


@dataclass
class Pending:
    kind: str  # confirm | choice | handoff
    request_id: str
    options: list[ChoiceOption] = field(default_factory=list)
    reprompted: bool = False


class VoiceConversation(IPCConversation):
    """IPC trust moments plus earcons, speech (read-back) and spoken answers (PRD §6.4, §6.6).

    While a question is open, `pending` says what kind of answer is expected; a final transcript (push-to-talk
    or hands-free) goes to `answer()`, which resolves the same request a click would. Unclear words never
    count as yes: the question stays open (one spoken re-prompt), and a timeout cancels.
    """

    def __init__(self, server: BrainServer, speaker: Speaker, cfg: Config) -> None:
        super().__init__(server, timeout_s=cfg.timeouts.confirm_ms / 1000)
        self.speaker = speaker
        self.pending: Pending | None = None
        self.on_question: Callable[[bool], Awaitable[None]] | None = None  # open / closed (listen mode)
        self.answers: list[dict[str, Any]] = []  # recent spoken answers (tests, reports)

    def _hindi(self) -> bool:
        return self.speaker.language != Language.en_IN

    async def _open(self, p: Pending) -> None:
        self.pending = p
        if self.on_question is not None:
            await self.on_question(True)

    async def _close(self) -> None:
        self.pending = None
        if self.on_question is not None:
            await self.on_question(False)

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        await self.speaker.earcon(EarconKind.needs_you)
        await self.speaker.say(confirm_speech(req, hindi=self._hindi()), force=True)
        await self._open(Pending("confirm", req.request_id))
        try:
            return await super().confirm(req, task_id=task_id)
        finally:
            await self._close()

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        await self.speaker.earcon(EarconKind.needs_you)
        await self.speaker.say(choice_speech(req, hindi=self._hindi()), force=True)
        await self._open(Pending("choice", req.request_id, list(req.options)))
        try:
            return await super().choose(req, task_id=task_id)
        finally:
            await self._close()

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        await self.speaker.earcon(EarconKind.needs_you)
        tail = " Ho jaye to 'ho gaya' boliye." if self._hindi() else " Say 'done' when you've finished."
        await self.speaker.say(req.message + tail, force=True)
        await self._open(Pending("handoff", req.request_id))
        try:
            return await super().handoff(req, task_id=task_id)
        finally:
            await self._close()

    async def tell(self, text: str, *, task_id: str) -> None:
        await self.speaker.say(text)

    async def answer(self, text: str) -> str:
        """A spoken answer to the open question: resolves it like a click. Returns what it was taken as."""
        p = self.pending
        if p is None:
            return "none"
        fut = self._waiting.get(p.request_id)
        if fut is None or fut.done():
            return "none"
        resp: UserResponse | None = None
        if p.kind == "confirm":
            a = confirm_answer(text)
            if a.kind == "yes":
                resp = UserResponse(
                    request_id=p.request_id, kind=UserResponseKind.confirm, via=ResponseVia.voice
                )
            elif a.kind in ("no", "cancel"):
                resp = UserResponse(
                    request_id=p.request_id, kind=UserResponseKind.cancel, via=ResponseVia.voice
                )
        elif p.kind == "choice":
            a = choice_answer(text, [o.label for o in p.options])
            if a.kind == "choice" and a.index is not None:
                resp = UserResponse(
                    request_id=p.request_id,
                    kind=UserResponseKind.choice,
                    choice_id=p.options[a.index].id,
                    via=ResponseVia.voice,
                )
            elif a.kind == "cancel":
                resp = UserResponse(
                    request_id=p.request_id, kind=UserResponseKind.cancel, via=ResponseVia.voice
                )
        else:
            a = handoff_answer(text)
            if a.kind == "done":
                resp = UserResponse(
                    request_id=p.request_id, kind=UserResponseKind.handoff_done, via=ResponseVia.voice
                )
            elif a.kind == "cancel":
                resp = UserResponse(
                    request_id=p.request_id, kind=UserResponseKind.cancel, via=ResponseVia.voice
                )
        self.answers = [
            *self.answers[-19:],
            {"kind": p.kind, "text": text, "taken_as": a.kind, "index": a.index},
        ]
        if resp is None:
            if not p.reprompted:
                p.reprompted = True
                await self.speaker.say(reprompt(p.kind, hindi=self._hindi()), force=True)
            return "unclear"
        fut.set_result(resp)
        return a.kind


def confirm_speech(req: ConfirmRequest, *, hindi: bool) -> str:
    parts = [req.title.rstrip(".") + "."]
    for f in req.readback:
        if f.label in ("Action",):
            continue
        parts.append(f"{f.label}: {f.spoken or f.value}.")
    parts.append("Karun? Haan ya nahi." if hindi else "Shall I? Yes or no.")
    return " ".join(parts)


def choice_speech(req: ChoiceRequest, *, hindi: bool) -> str:
    opts = [o for o in req.options if o.id != "none"]
    listed = ", ".join(f"{n}: {o.label}" for n, o in enumerate(opts, 1))
    return f"{req.question} {listed}." + (" Kaunsa?" if hindi else " Which one?")


def reprompt(kind: str, *, hindi: bool) -> str:
    if kind == "confirm":
        return "Haan ya nahi?" if hindi else "Yes or no?"
    if kind == "choice":
        return (
            "Number boliye, jaise 'pehla' ya 'doosra'."
            if hindi
            else "Say the number, like 'first' or 'second'."
        )
    return "Ho jaye to 'ho gaya' boliye." if hindi else "Say 'done' when you've finished."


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
        self._own_providers = providers is None
        self._session: TaskSession | None = None
        self._session_cm: contextlib.AbstractAsyncContextManager[TaskSession] | None = None
        self.task: asyncio.Task[TaskResult] | None = None
        self.task_id: str | None = None
        # The running task's id when the caller chose it (the control channel, ADR-0031); else None.
        self.current_task_id: str | None = None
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
            on_hands_free=self._hands_free,
            on_ptt_start=self._prefetch,
        )
        self._session_lock = asyncio.Lock()
        self._starting = False
        self.conversation.on_question = self._question
        self.ignored: list[str] = []  # hands-free words that were neither a control phrase nor an answer
        server.on("command.text", self._on_text)
        server.on("run.control", self._on_run_control)
        # Teach mode (ADR-0016): while recording, push-to-talk is narration, not commands.
        self.teach = TeachService(
            server,
            self.conversation,
            home=home or support_dir(),
            say=self._say,
            preview_ms=cfg.timeouts.preview_ms,
        )

    async def _say(self, text: str) -> None:
        await self.speaker.say(text, force=True)

    @staticmethod
    def _is_teach(text: str) -> bool:
        return Router.rules(normalize(text)) == Intent.teach

    @property
    def running(self) -> bool:
        # `_starting`: a command is being set up (the first one builds the session, which takes seconds); a
        # second command arriving then must not start a second task on the same runner.
        return self._starting or (self.task is not None and not self.task.done())

    def _kinds(self) -> frozenset[ControlKind]:
        if self.conversation.pending is not None:
            return frozenset()  # the words answer the question (stop → cancel is part of the answers)
        if self.running:
            return frozenset({"stop", "pause", "reject"})
        if self.paused_task:
            return frozenset({"resume", "stop"})
        return frozenset()

    async def _prefetch(self) -> None:
        """Push-to-talk down (ADR-0022): build the session (Laya loaded) and warm the cloud clients while the
        user is still speaking. Errors are left to the command itself."""
        if self._session is not None:
            self._session.runner.cancel_spoken_replies()  # the user is speaking again
        try:
            session = await self._runner()
            await session.providers.warm()
        except Exception as e:
            log.debug("prefetch failed", extra={"error": type(e).__name__})

    async def _runner(self) -> TaskSession:
        async with self._session_lock:  # the prefetch and the command may both ask first
            return await self._runner_locked()

    async def _runner_locked(self) -> TaskSession:
        if self._session is None:
            providers = self._providers or build_providers(self.cfg, home=self.home)
            self._providers = providers
            self._session_cm = task_session(
                self.server, self.cfg, self.conversation, home=self.home or support_dir(), providers=providers
            )
            self._session = await self._session_cm.__aenter__()
        return self._session

    # ------------------------------------------------------------------ listening (ADR-0010)
    async def _listen_for_run(self) -> None:
        if self.cfg.voice.hands_free_during_runs and self.running:
            await self.loop.listen("run", hold_on_speech=True, task_id=self.task_id)
        else:
            await self.loop.listen("off")

    async def _question(self, open_: bool) -> None:
        if open_ and self.cfg.voice.hands_free_answers:
            await self.loop.listen("answer", task_id=self.task_id)
        elif not open_:
            await self._listen_for_run()

    async def _hands_free(self, u: Utterance) -> None:
        text = (u.final or "").strip()
        if self.conversation.pending is not None:
            self.speaker.language = language_of(u.language, text) if text else self.speaker.language
            await self.conversation.answer(text)
            return
        self.ignored = [*self.ignored[-19:], text]
        log.info("hands-free words ignored (not a control phrase)", extra={"chars": len(text)})

    async def _command(self, u: Utterance) -> None:
        text = (u.final or "").strip()
        self.speaker.language = language_of(u.language, text)
        if self.conversation.pending is not None:
            await self.conversation.answer(text)
            return
        if self.teach.active:
            await self.teach.utterance(text, started_monotonic=u.started)
            return
        if self._is_teach(text) and not self.running:
            await self.teach.start(self.pinned_bundle_id)
            return
        await self._start(text, spoken=True, issued_at=u.started, utterance=u)

    async def _start(
        self,
        text: str,
        *,
        spoken: bool,
        bundle_id: str | None = None,
        issued_at: float | None = None,
        utterance: Utterance | None = None,
        task_id: str | None = None,
        actor: str | None = None,
    ) -> bool:
        if self.running:
            await self.speaker.say("I'm still working on the last task. Say stop first.", force=True)
            return False
        self._starting = True
        try:
            session = await self._runner()
        finally:
            self._starting = False
        self.paused_task = None
        session.runner.cancel_spoken_replies()  # a new command: the last one's unsaid reply is dropped
        app = self.pinned_bundle_id or bundle_id
        if app:
            session.runner._set_app(app)
        else:
            session.runner._set_app_none()  # each command acts on the app in front at that moment
        self._stop_requested = False
        self.current_task_id = task_id
        self.task = asyncio.create_task(
            self._run(
                session,
                text,
                spoken=spoken,
                issued_at=issued_at,
                utterance=utterance,
                task_id=task_id,
                actor=actor,
            )
        )
        return True

    # ------------------------------------------------------------------ typed commands + buttons (ADR-0012)
    async def _on_text(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, CommandText)
        text = msg.payload.text.strip()
        if not text:
            return
        if self.conversation.pending is not None:
            # Questions are answered on their card (or by voice); typed text never counts as a yes.
            await self.speaker.say("Please answer the open question first.", force=True)
            return
        if self.teach.active:
            await self.teach.utterance(text)
            return
        if self._is_teach(text) and not self.running:
            await self.teach.start(self.pinned_bundle_id or msg.payload.bundle_id)
            return
        await self._start(text, spoken=False, bundle_id=msg.payload.bundle_id)

    async def _on_run_control(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, RunControl)
        action = msg.payload.action
        session = self._session
        log.info("run control", extra={"action": action.value, "running": self.running})
        if action in (RunControlAction.pause, RunControlAction.stop):
            if self.running and session is not None:
                # The app tripped its guard already (the current action is cancelled); stop the step here.
                self._stop_requested = action == RunControlAction.stop
                session.runner.interrupt("stop_button")
            elif action == RunControlAction.stop and (msg.payload.task_id or self.paused_task):
                task_id = msg.payload.task_id or self.paused_task
                assert task_id is not None
                session = session or await self._runner()
                loaded = session.store.load(task_id)
                if loaded is None or loaded[1] not in ("paused", "waiting_user"):
                    return  # never rewrite a finished task
                await self._cancel_stored(task_id)
                if task_id == self.paused_task:
                    self.paused_task = None
                self.task_id = task_id
                await self.speaker.earcon(EarconKind.stopped)
                await self._publish_cancelled(session)
            return
        if self.running:
            return
        # Resume: the given task (Console inbox) or the one paused in this session.
        task_id = msg.payload.task_id or self.paused_task
        if task_id is None:
            return
        session = session or await self._runner()
        loaded = session.store.load(task_id)
        if loaded is None or loaded[1] not in ("paused", "waiting_user"):
            log.info("resume ignored: not paused", extra={"task_id": task_id})
            return
        self.paused_task = None
        self.task = asyncio.create_task(self._resume(session, task_id))

    async def _publish_cancelled(self, session: TaskSession | None) -> None:
        """A paused task cancelled from the UI: tell Mission Control it is over."""
        if session is None or self.task_id is None:
            return
        loaded = session.store.load(self.task_id)
        if loaded is None:
            return
        st = loaded[0]
        upd = TaskUpdate(
            title=st.goal[:80],
            status=TaskStatus.cancelled,
            trace_id=st.task_id,
            steps=[],
            summary="Stopped. Nothing more was changed.",
            outcome="cancelled",
        )
        with contextlib.suppress(Exception):
            await self.server.broadcast("task.update", upd, task_id=st.task_id)

    async def _run(
        self,
        session: TaskSession,
        text: str,
        *,
        spoken: bool = True,
        issued_at: float | None = None,
        utterance: Utterance | None = None,
        task_id: str | None = None,
        actor: str | None = None,
    ) -> TaskResult:
        await asyncio.sleep(0)  # self.task is set: listening sees a running task
        await self._listen_for_run()
        try:
            # The command's moment is push-to-talk down: a stop while speaking still blocks it (ADR-0025).
            res = await session.runner.run(
                text, spoken=spoken, issued_at=issued_at, task_id=task_id, actor=actor
            )
        finally:
            await self.loop.listen("off")
        if utterance is not None and utterance.ended_at is not None:
            # Voice clocks (SPEED_PLAN §2, S24), all from push-to-talk release as the brain saw it.
            t = utterance.timings()
            if t["ack_ms"] is not None:
                res.lat("ack_after_release", t["ack_ms"])
            if t["final_after_release_ms"] is not None:
                res.lat("stt_final_after_release", t["final_after_release_ms"])
            res.lat("done_after_release", (time.monotonic() - utterance.ended_at) * 1000)
            log.info("voice timing", extra={"task_id": res.task_id, **t})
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
            # The app's guard pauses at once (a held action is refused), then the runner stops its step.
            await self.loop.hold("pause", u, f"voice {m.kind}: {m.phrase}", force=True)
            session.runner.interrupt("voice")
            return
        await self.loop.hold("release", u, f"{m.kind} not applicable now")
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
        await asyncio.sleep(0)
        await self._listen_for_run()
        try:
            res = await session.runner.resume(task_id)
        finally:
            await self.loop.listen("off")
        return await self._finished(res)

    async def aclose(self) -> None:
        await self.teach.aclose()
        if self.running and self.task is not None:
            self.task.cancel()
            with contextlib.suppress(BaseException):
                await self.task
        if self._session_cm is not None:
            with contextlib.suppress(Exception):
                await self._session_cm.__aexit__(None, None, None)
        # The session never closes providers it was given; close them only if this service built them.
        if self._providers is not None and self._own_providers:
            await self._providers.aclose()
        await self.speech.aclose()


@asynccontextmanager
async def voice_service(server: BrainServer, cfg: Config) -> AsyncIterator[VoiceService]:
    svc = VoiceService(server, cfg)
    try:
        yield svc
    finally:
        await svc.aclose()
