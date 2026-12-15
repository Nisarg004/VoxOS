"""L0 voice loop (PRD §5.1, §6.1): push-to-talk → Sarvam realtime STT → captions → control phrase or command.

The app sends `voice.event` (ptt_start / ptt_end / ptt_cancel) and `audio.frame`s (PCM16 16 kHz, tagged
with the utterance id). For each utterance this loop opens one realtime STT session (manual endpointing:
key-up ends the speech, so there is no server silence wait), buffers frames until the session is open,
streams them, and on key-up flushes and waits for the final transcript.

- Partials go to the voice bar (`ui.state.caption_partial`) and are checked for control phrases when the
  owner says which kinds apply (e.g. stop/pause during a run): a match acts at once, before the final.
- The final transcript goes to the voice bar (`ui.state.caption`) and then to `on_control` (a control
  phrase allowed right now) or `on_command`.
- Timings (key-up → final, key-up → control) are kept per utterance for the latency report.

Hands-free utterances (ADR-0010) arrive as `speech_start` (hands_free, held) … `speech_end` while the brain
has listening on. They never start a task: their final transcript goes to `on_hands_free`, which answers a
pending question, acts on a control phrase, or ignores the words. Every held utterance gets a verdict
(`voice.hold`): pause for stop/pause phrases (also on partials, before the final), release otherwise, pause
when the speech couldn't be transcribed (it might have been "ruko"). Several utterances may be in flight.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.server import ServerConnection

from voxos_brain.config import Config
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.providers.errors import ProviderError
from voxos_brain.providers.sarvam import SarvamSpeech, SttEvent, SttStream
from voxos_brain.schemas.generated.common import PulseState
from voxos_brain.schemas.generated.ipc.audio_frame import AudioFrame
from voxos_brain.schemas.generated.ipc.earcon import Earcon, EarconKind
from voxos_brain.schemas.generated.ipc.ui_state import UIState
from voxos_brain.schemas.generated.ipc.voice_event import VoiceEvent, VoiceEventKind
from voxos_brain.schemas.generated.ipc.voice_hold import HoldAction, VoiceHold
from voxos_brain.schemas.generated.ipc.voice_listen import ListenMode, VoiceListen
from voxos_brain.voice.control import ControlKind, ControlMatch, match

log = logging.getLogger("voxos.voice.loop")


@dataclass
class Utterance:
    id: str
    started: float = field(default_factory=time.monotonic)
    frames: asyncio.Queue[bytes | None] = field(default_factory=asyncio.Queue)
    ended_at: float | None = None  # brain receive time of ptt_end
    partial: str = ""
    final: str | None = None
    language: str | None = None
    control: ControlMatch | None = None
    control_at: float | None = None
    final_at: float | None = None
    error: str | None = None
    audio_bytes: int = 0
    hands_free: bool = False
    held: bool = False
    start_t_ms: float | None = None  # app clock at speech start (hands-free) / key-down
    end_t_ms: float | None = None  # app clock at speech end / key-up
    verdict: str | None = None  # held utterances: "release" | "pause"
    ack_ms: float | None = None  # the app's own key-up acknowledgement (earcon + Pulse), S24
    connect_ms: float | None = None  # opening the realtime STT session (S24: is a warm socket worth it?)

    def timings(self) -> dict[str, float | None]:
        def ms(t: float | None) -> float | None:
            return None if t is None or self.ended_at is None else round((t - self.ended_at) * 1000, 1)

        return {
            "ack_ms": self.ack_ms,
            "connect_ms": self.connect_ms,
            "final_after_release_ms": ms(self.final_at),
            "control_after_release_ms": ms(self.control_at),
        }


CommandHandler = Callable[[Utterance], Awaitable[None]]
HandsFreeHandler = Callable[[Utterance], Awaitable[None]]
ControlHandler = Callable[[Utterance, ControlMatch], Awaitable[None]]
KindsProvider = Callable[[], frozenset[ControlKind]]


class VoiceLoop:
    def __init__(
        self,
        server: BrainServer,
        speech: SarvamSpeech,
        cfg: Config,
        *,
        on_command: CommandHandler,
        on_control: ControlHandler,
        control_kinds: KindsProvider,
        on_hands_free: HandsFreeHandler | None = None,
        on_ptt_start: Callable[[], Coroutine[Any, Any, None]] | None = None,
    ) -> None:
        self.on_ptt_start = on_ptt_start  # prefetch while the user speaks (ADR-0022); never awaited
        self._prefetch: asyncio.Task[None] | None = None
        self.server = server
        self.speech = speech
        self.cfg = cfg
        self.on_command = on_command
        self.on_control = on_control
        self.on_hands_free = on_hands_free
        self.control_kinds = control_kinds
        self.current: Utterance | None = None  # the latest utterance
        self.active: dict[str, tuple[Utterance, asyncio.Task[None]]] = {}
        self.history: list[Utterance] = []  # recent utterances (timings, tests)
        server.on("voice.event", self._on_event)
        server.on("audio.frame", self._on_frame)

    # ------------------------------------------------------------------ IPC
    async def _on_event(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, VoiceEvent)
        await self.accept_event(msg.payload)

    async def accept_event(self, ev: VoiceEvent) -> None:
        """A voice event from the app (or from an eval that feeds audio the way the app sends it)."""
        if ev.event == VoiceEventKind.ptt_start:
            await self._cancel_all()
            self._begin(Utterance(ev.utterance_id or f"u-{time.monotonic_ns()}", start_t_ms=ev.t_ms))
            if self.on_ptt_start is not None and (self._prefetch is None or self._prefetch.done()):
                self._prefetch = asyncio.get_running_loop().create_task(self.on_ptt_start())
        elif ev.event == VoiceEventKind.speech_start and ev.hands_free:
            u = Utterance(
                ev.utterance_id or f"h-{time.monotonic_ns()}",
                hands_free=True,
                held=bool(ev.held),
                start_t_ms=ev.t_ms,
            )
            self._begin(u)
        elif ev.event in (VoiceEventKind.ptt_end, VoiceEventKind.speech_end):
            if ev.event == VoiceEventKind.speech_end and not ev.hands_free:
                return
            cur = self._find(ev.utterance_id)
            if cur is not None and cur.ended_at is None:
                cur.ended_at = time.monotonic()
                cur.end_t_ms = ev.t_ms
                cur.ack_ms = _ack_ms(ev.detail)
                cur.frames.put_nowait(None)
        elif ev.event == VoiceEventKind.ptt_cancel:
            await self._cancel_all()
            await self._ui(PulseState.idle)
        elif ev.event == VoiceEventKind.mic_denied:
            await self._ui(
                PulseState.needs_you, hint="Microphone access is off: System Settings → Privacy → Microphone."
            )

    def _begin(self, u: Utterance) -> None:
        self.current = u
        self.active[u.id] = (u, asyncio.create_task(self._run_guarded(u)))

    def _find(self, utterance_id: str | None) -> Utterance | None:
        if utterance_id is not None:
            hit = self.active.get(utterance_id)
            return hit[0] if hit else None
        return self.current

    async def _on_frame(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, AudioFrame)
        await self.accept_frame(msg.payload)

    async def accept_frame(self, f: AudioFrame) -> None:
        u = self._find(f.utterance_id or None)
        if u is None or u.ended_at is not None:
            return
        pcm = base64.b64decode(f.pcm16_b64)
        u.audio_bytes += len(pcm)
        u.frames.put_nowait(pcm)

    async def _cancel_all(self) -> None:
        for u, task in list(self.active.values()):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            if u.held and u.verdict is None:
                await self.hold("pause", u, "cancelled")  # never leave a hold unresolved
        self.active.clear()
        self.current = None

    async def hold(self, action: str, u: Utterance, reason: str, *, force: bool = False) -> None:
        """The verdict on a held utterance (once). `force`: send a pause even if nothing was held (a stop
        phrase while the guard wasn't armed, e.g. during planning)."""
        if (not u.held and not force) or u.verdict is not None:
            return
        u.verdict = action
        with contextlib.suppress(Exception):
            await self.server.broadcast(
                "voice.hold", VoiceHold(action=HoldAction(action), utterance_id=u.id, reason=reason)
            )

    async def listen(self, mode: str, *, hold_on_speech: bool = False, task_id: str | None = None) -> None:
        msg = VoiceListen(
            mode=ListenMode(mode),
            hold_on_speech=hold_on_speech,
            max_utterance_ms=self.cfg.voice.hands_free_max_utterance_ms,
            task_id=task_id,
        )
        with contextlib.suppress(Exception):
            await self.server.broadcast("voice.listen", msg)

    # ------------------------------------------------------------------ one utterance
    async def _run_guarded(self, u: Utterance) -> None:
        try:
            await self._run(u)
        finally:
            if u.held and u.verdict is None and not asyncio.current_task().cancelling():  # type: ignore[union-attr]
                await self.hold("release", u, "no control phrase")
            hit = self.active.get(u.id)
            if hit is not None and hit[0] is u:
                del self.active[u.id]

    async def _run(self, u: Utterance) -> None:
        if not u.hands_free:
            await self._ui(PulseState.listening)
        try:
            t_open = time.monotonic()
            async with self.speech.stream(
                language=self.cfg.voice.language,
                mode=self.cfg.voice.stt_mode,
                stream_type=self.cfg.voice.stt_stream_type,
            ) as stream:
                u.connect_ms = round((time.monotonic() - t_open) * 1000, 1)
                reader = asyncio.create_task(self._read(u, stream))
                try:
                    await self._pump(u, stream)
                    await asyncio.wait_for(reader, self.cfg.voice.stt_timeout_s)
                except TimeoutError:
                    u.error = "no final transcript in time"
                finally:
                    if not reader.done():
                        reader.cancel()
        except ProviderError as e:
            u.error = f"{e.kind.value}: {e.message}"
            log.warning("speech-to-text failed", extra={"kind": e.kind.value})
        self.history = [*self.history[-19:], u]
        if u.hands_free:
            await self._hands_free_final(u)
            return
        if u.error and u.final is None:
            await self._earcon(EarconKind.error)
            await self._ui(PulseState.idle, hint=_stt_hint(u.error))
            return
        text = (u.final or "").strip()
        if not text:
            # The app already said "heard" on key-up (S24): say that nothing was understood after all.
            await self._earcon(EarconKind.error)
            await self._ui(
                PulseState.idle, caption="", hint="I didn't catch that. Hold ⌥Space and say it again."
            )
            return
        await self._ui(PulseState.planning, caption=text)
        if u.control is not None:
            return  # already acted on the partial
        kinds = self.control_kinds()
        m = match(text, allow=kinds, max_extra_words=_extra(kinds)) if kinds else None
        if m is not None:
            u.control, u.control_at = m, time.monotonic()
            await self.on_control(u, m)
            return
        await self._earcon(EarconKind.heard)
        await self.on_command(u)

    async def _hands_free_final(self, u: Utterance) -> None:
        if u.control is not None:
            return  # acted on a partial (the hold verdict went with it)
        text = (u.final or "").strip()
        if u.error and not text:
            # Couldn't transcribe: it might have been "ruko". Safe direction: pause (then "continue").
            await self.hold("pause", u, "speech not understood")
            if u.held:
                await self._ui(PulseState.needs_you, hint=_stt_hint(u.error))
            return
        if text:
            await self._ui(PulseState.listening, caption=text)
        kinds = self.control_kinds()
        m = match(text, allow=kinds, max_extra_words=_extra(kinds)) if kinds and text else None
        if m is not None:
            u.control, u.control_at = m, time.monotonic()
            await self.on_control(u, m)
            return
        if self.on_hands_free is not None and text:
            await self.on_hands_free(u)

    async def _pump(self, u: Utterance, stream: SttStream) -> None:
        while True:
            pcm = await u.frames.get()
            if pcm is None:
                await stream.speech_end()
                return
            await stream.send(pcm)

    async def _read(self, u: Utterance, stream: SttStream) -> None:
        async for ev in stream.events():
            if ev.kind == "partial":
                await self._partial(u, ev)
            elif ev.kind == "final":
                u.final, u.language, u.final_at = ev.text, ev.language, ev.t
                return
            elif ev.kind == "error":
                u.error = ev.detail
                if ev.fatal:
                    return
            elif ev.kind == "end":
                return

    async def _partial(self, u: Utterance, ev: SttEvent) -> None:
        if not ev.text or ev.text == u.partial:
            return
        u.partial = ev.text
        await self._ui(PulseState.listening, partial=ev.text)
        kinds = self.control_kinds() & {"stop", "pause"}
        if kinds and u.control is None:
            m = match(ev.text, allow=frozenset(kinds), max_extra_words=1)
            if m is not None:
                u.control, u.control_at = m, time.monotonic()
                await self.on_control(u, m)

    # ------------------------------------------------------------------ UI
    async def _ui(
        self,
        pulse: PulseState,
        *,
        caption: str | None = None,
        partial: str | None = None,
        hint: str | None = None,
    ) -> None:
        state = UIState(pulse=pulse, caption=caption, caption_partial=partial, hint=hint)
        with contextlib.suppress(Exception):
            await self.server.broadcast("ui.state", state)

    async def _earcon(self, kind: EarconKind) -> None:
        if self.cfg.voice.earcons:
            with contextlib.suppress(Exception):
                await self.server.broadcast("earcon", Earcon(kind=kind))


def _ack_ms(detail: str | None) -> float | None:
    """`ack_ms=0.42` in the app's ptt_end detail: how long its key-up acknowledgement took (S24)."""
    for part in (detail or "").split():
        if part.startswith("ack_ms="):
            with contextlib.suppress(ValueError):
                return float(part.removeprefix("ack_ms="))
    return None


def _extra(kinds: frozenset[ControlKind]) -> int:
    # "chalo, settings kholo" while paused is a command, not "resume": resume/yes/no allow one extra word.
    return 3 if kinds <= {"stop", "pause", "reject"} else 1


def _stt_hint(error: str) -> str:
    if error.startswith("missing_key") or error.startswith("auth"):
        return "Speech service key missing or rejected (SARVAM_API_KEY in .env)."
    if error.startswith("quota"):
        return "Speech service: no credit left or rate-limited."
    return "I couldn't hear that clearly. Please try again."
