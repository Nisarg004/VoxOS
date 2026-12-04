"""Speech output (PRD §6.2): earcons first, speech second; speak in the user's language.

Text is synthesized with Sarvam Bulbul and sent to the app as WAV in `speak.audio_b64`. If synthesis fails
(no key, no credit, network), `speak` goes out with text only and the app speaks it with the built-in
AVSpeech voice (the instant fallback). The app stops playback at once on barge-in (push-to-talk or Esc).
"""

from __future__ import annotations

import base64
import contextlib
import logging
import uuid

from voxos_brain.config import Config
from voxos_brain.ipc.server import BrainServer
from voxos_brain.providers.errors import ProviderError
from voxos_brain.providers.sarvam import SarvamSpeech
from voxos_brain.schemas.generated.common import Language
from voxos_brain.schemas.generated.ipc.earcon import Earcon, EarconKind
from voxos_brain.schemas.generated.ipc.speak import Speak, SpeakAudioFormat, SpeakPriority

log = logging.getLogger("voxos.voice.speaker")

# Messages that add nothing over the "done" earcon (PRD §6.2: speak only when it adds information).
SILENT = {"done.", "done", "ho gaya.", "ho gaya"}


def language_of(sarvam_language: str | None, text: str = "") -> Language:
    """Sarvam reports hi-IN for Hinglish; Latin words in a hi-IN transcript mean mixed."""
    if sarvam_language == "en-IN":
        return Language.en_IN
    if sarvam_language == "hi-IN":
        has_latin = any("a" <= ch.lower() <= "z" for ch in text)
        return Language.mixed if has_latin else Language.hi_IN
    return Language.mixed


class Speaker:
    def __init__(self, server: BrainServer, speech: SarvamSpeech | None, cfg: Config) -> None:
        self.server = server
        self.speech = speech
        self.cfg = cfg
        self.language: Language = Language.mixed  # the language the user last spoke
        self.last_error: str | None = None

    async def earcon(self, kind: EarconKind) -> None:
        if self.cfg.voice.earcons:
            with contextlib.suppress(Exception):
                await self.server.broadcast("earcon", Earcon(kind=kind))

    async def say(
        self, text: str, *, priority: SpeakPriority = SpeakPriority.normal, force: bool = False
    ) -> str | None:
        """Speak `text` unless it adds nothing (or speech is off). Returns the speak id, or None."""
        text = text.strip()
        if not text or self.cfg.voice.speak == "never":
            return None
        if not force and text.lower() in SILENT:
            return None
        speak_id = f"sp-{uuid.uuid4().hex[:8]}"
        msg = Speak(
            text=text, language=self.language, priority=priority, interruptible=True, speak_id=speak_id
        )
        if self.speech is not None and self.cfg.providers.tts == "sarvam":
            try:
                wav = await self.speech.synthesize(
                    text,
                    language="en-IN" if self.language == Language.en_IN else "hi-IN",
                    speaker=self.cfg.voice.tts_speaker,
                    pace=self.cfg.voice.tts_pace,
                )
                msg = msg.model_copy(
                    update={"audio_b64": base64.b64encode(wav).decode(), "audio_format": SpeakAudioFormat.wav}
                )
                self.last_error = None
            except ProviderError as e:
                self.last_error = f"{e.kind.value}: {e.message}"
                log.warning("cloud TTS failed; local voice", extra={"kind": e.kind.value})
        with contextlib.suppress(Exception):
            await self.server.broadcast("speak", msg)
        return speak_id
