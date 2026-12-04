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
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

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

    def timings(self) -> dict[str, float | None]:
        def ms(t: float | None) -> float | None:
            return None if t is None or self.ended_at is None else round((t - self.ended_at) * 1000, 1)

        return {"final_after_release_ms": ms(self.final_at), "control_after_release_ms": ms(self.control_at)}


CommandHandler = Callable[[Utterance], Awaitable[None]]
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
    ) -> None:
        self.server = server
        self.speech = speech
        self.cfg = cfg
        self.on_command = on_command
        self.on_control = on_control
        self.control_kinds = control_kinds
        self.current: Utterance | None = None
        self._task: asyncio.Task[None] | None = None
        self.history: list[Utterance] = []  # recent utterances (timings, tests)
        server.on("voice.event", self._on_event)
        server.on("audio.frame", self._on_frame)

    # ------------------------------------------------------------------ IPC
    async def _on_event(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, VoiceEvent)
        ev = msg.payload
        if ev.event == VoiceEventKind.ptt_start:
            await self._cancel_current()
            u = Utterance(ev.utterance_id or f"u-{time.monotonic_ns()}")
            self.current = u
            self._task = asyncio.create_task(self._run(u))
        elif ev.event == VoiceEventKind.ptt_end:
            cur = self.current
            if cur is not None and (ev.utterance_id in (None, cur.id)) and cur.ended_at is None:
                cur.ended_at = time.monotonic()
                cur.frames.put_nowait(None)
        elif ev.event == VoiceEventKind.ptt_cancel:
            await self._cancel_current()
            await self._ui(PulseState.idle)
        elif ev.event == VoiceEventKind.mic_denied:
            await self._ui(
                PulseState.needs_you, hint="Microphone access is off: System Settings → Privacy → Microphone."
            )

    async def _on_frame(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, AudioFrame)
        f = msg.payload
        u = self.current
        if u is None or u.ended_at is not None or (f.utterance_id and f.utterance_id != u.id):
            return
        pcm = base64.b64decode(f.pcm16_b64)
        u.audio_bytes += len(pcm)
        u.frames.put_nowait(pcm)

    async def _cancel_current(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self._task, self.current = None, None

    # ------------------------------------------------------------------ one utterance
    async def _run(self, u: Utterance) -> None:
        await self._ui(PulseState.listening)
        try:
            async with self.speech.stream(
                language=self.cfg.voice.language,
                mode=self.cfg.voice.stt_mode,
                stream_type=self.cfg.voice.stt_stream_type,
            ) as stream:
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
        if u.error and u.final is None:
            await self._earcon(EarconKind.error)
            await self._ui(PulseState.idle, hint=_stt_hint(u.error))
            return
        text = (u.final or "").strip()
        await self._ui(PulseState.planning if text else PulseState.idle, caption=text)
        if not text:
            return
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


def _extra(kinds: frozenset[ControlKind]) -> int:
    # "chalo, settings kholo" while paused is a command, not "resume": resume/yes/no allow one extra word.
    return 3 if kinds <= {"stop", "pause", "reject"} else 1


def _stt_hint(error: str) -> str:
    if error.startswith("missing_key") or error.startswith("auth"):
        return "Speech service key missing or rejected (SARVAM_API_KEY in .env)."
    if error.startswith("quota"):
        return "Speech service: no credit left or rate-limited."
    return "I couldn't hear that clearly. Please try again."
