"""Sarvam speech: realtime STT (saaras), REST STT, Bulbul TTS (PRD §3.2, §6; facts in docs/DEPENDENCIES.md).

Docs checked 2026-12-04 (docs.sarvam.ai). Raw HTTP/WebSocket rather than the `sarvamai` SDK, whose README
still shows retired names.

- Auth: header `api-subscription-key` (REST) / `API-Subscription-Key` (WebSocket). The key is never logged.
- Realtime STT: `wss://api.sarvam.ai/speech-to-text-realtime/ws?language_code=…&model=…&stream_type=…&mode=…
  &endpointing=manual&encoding=linear16&sample_rate=16000`. Push-to-talk knows when speech starts and ends,
  so endpointing is manual: `speech_start` at key-down, `speech_end` + `flush` at key-up (no server silence
  wait). Audio: `{"event":"audio_input","audio":<base64 PCM16>}` in ~100 ms chunks. Server:
  `transcript.partial` / `transcript.final` (`text`, `language`, `language_confidence`), `vad.*`, `error`,
  `session.end`.
- REST STT: `POST /speech-to-text` multipart (`file`, `model`, `mode`, `language_code`=`unknown` for auto);
  ≤ 30 s of audio. Used for fixtures/WER and as the non-streaming path.
- TTS: `POST /text-to-speech` JSON (`text` ≤ 2,500 chars, `language_code`, `model`, `speaker`, `pace`,
  `speech_sample_rate`, `output_audio_codec`) → `audios: [base64]`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from voxos_brain.providers.base import Health, Location
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.secrets import SARVAM, SecretStore

NAME = "sarvam"
API = "https://api.sarvam.ai"
WS = "wss://api.sarvam.ai"
TTS_LANGS = {"hi-IN", "en-IN"}  # the languages VoxOS speaks (the API has more)

EventKind = Literal["partial", "final", "speech_start", "speech_end", "begin", "end", "error"]


@dataclass(frozen=True)
class SttEvent:
    kind: EventKind
    text: str = ""
    language: str | None = None
    language_confidence: float | None = None
    utterance_idx: int | None = None
    t: float = 0.0  # monotonic time the event arrived
    detail: str = ""
    fatal: bool = False


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None
    language_probability: float | None
    latency_ms: float


def _http_error(resp: httpx.Response) -> ProviderError:
    status = resp.status_code
    code, message = "", f"HTTP {status}"
    try:
        err = resp.json().get("error") or {}
        code = str(err.get("code") or "")
        message = str(err.get("message") or message)[:300]
    except (ValueError, AttributeError):
        pass
    if status in (401, 403) or code == "invalid_api_key_error":
        kind = ErrorKind.auth
    elif status == 402 or code == "insufficient_quota_error":
        kind = ErrorKind.quota
    elif status == 429:
        kind = ErrorKind.rate_limit
    elif status >= 500:
        kind = ErrorKind.unavailable
    else:
        kind = ErrorKind.bad_request
    return ProviderError(NAME, kind, f"{code or status}: {message}", status=status)


def _ws_close_error(code: int | None, reason: str) -> ProviderError:
    if code == 1003:
        kind = ErrorKind.quota  # rate limit, quota or invalid key (the docs group them)
    elif code == 1008:
        kind = ErrorKind.timeout  # inactivity
    elif code == 4000:
        kind = ErrorKind.bad_request
    else:
        kind = ErrorKind.unavailable
    return ProviderError(NAME, kind, f"websocket closed {code}: {reason[:200]}")


def stt_language(pinned: str) -> str:
    return "auto" if pinned == "auto" else pinned


class SarvamSpeech:
    """STT (streaming + REST) and TTS over one key."""

    location: Location = "cloud"

    def __init__(
        self,
        secrets: SecretStore,
        *,
        stt_model: str = "saaras:v4",
        tts_model: str = "bulbul:v3",
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        api: str = API,
        ws: str = WS,
    ) -> None:
        self.name = f"{NAME}:{stt_model}+{tts_model}"
        self.stt_model = stt_model
        self.tts_model = tts_model
        self._secrets = secrets
        self._api = api.rstrip("/")
        self._ws = ws.rstrip("/")
        self._client = httpx.AsyncClient(timeout=timeout_s, transport=transport)

    def _key(self) -> str:
        key = self._secrets.get(SARVAM)
        if not key:
            raise ProviderError(
                NAME, ErrorKind.missing_key, "SARVAM_API_KEY is not set (VoxOS Settings, or .env)"
            )
        return key

    async def _post(self, path: str, **kw: Any) -> dict[str, Any]:
        headers = {"api-subscription-key": self._key()}
        try:
            resp = await self._client.post(f"{self._api}{path}", headers=headers, **kw)
        except httpx.TimeoutException:
            raise ProviderError(NAME, ErrorKind.timeout, f"{path}: no reply") from None
        except httpx.TransportError as e:
            raise ProviderError(NAME, ErrorKind.unavailable, f"{path}: {type(e).__name__}") from None
        if resp.status_code != 200:
            raise _http_error(resp)
        try:
            data = resp.json()
        except ValueError:
            raise ProviderError(NAME, ErrorKind.unavailable, f"{path}: reply is not JSON") from None
        if not isinstance(data, dict):
            raise ProviderError(NAME, ErrorKind.unavailable, f"{path}: unexpected reply")
        return data

    # ------------------------------------------------------------------ STT (REST)
    async def transcribe(
        self, wav: bytes, *, language: str = "auto", mode: str = "codemix", filename: str = "audio.wav"
    ) -> Transcript:
        t0 = time.perf_counter()
        data = await self._post(
            "/speech-to-text",
            files={"file": (filename, wav, "audio/wav")},
            data={
                "model": self.stt_model,
                "mode": mode,
                "language_code": "unknown" if language == "auto" else language,
            },
        )
        return Transcript(
            text=str(data.get("transcript") or ""),
            language=data.get("language_code"),
            language_probability=data.get("language_probability"),
            latency_ms=(time.perf_counter() - t0) * 1000,
        )

    # ------------------------------------------------------------------ STT (realtime)
    def stream(
        self, *, language: str = "auto", mode: str = "codemix", stream_type: str = "fast"
    ) -> SttStream:
        query = {
            "language_code": stt_language(language),
            "model": self.stt_model,
            "stream_type": stream_type,
            "mode": mode,
            "endpointing": "manual",
            "encoding": "linear16",
            "sample_rate": "16000",
        }
        return SttStream(f"{self._ws}/speech-to-text-realtime/ws?{urlencode(query)}", self._key)

    # ------------------------------------------------------------------ TTS
    async def synthesize(
        self, text: str, *, language: str, speaker: str = "shubh", pace: float = 1.0, sample_rate: int = 22050
    ) -> bytes:
        """WAV bytes for `text` (≤ 2,500 characters)."""
        if not text.strip():
            raise ProviderError(NAME, ErrorKind.bad_request, "empty text")
        lang = language if language in TTS_LANGS else "hi-IN"  # "mixed" (Hinglish) is spoken as hi-IN
        data = await self._post(
            "/text-to-speech",
            json={
                "text": text[:2500],
                "language_code": lang,
                "model": self.tts_model,
                "speaker": speaker,
                "pace": pace,
                "speech_sample_rate": sample_rate,
                "output_audio_codec": "wav",
            },
        )
        audios = data.get("audios") or []
        if not audios:
            raise ProviderError(NAME, ErrorKind.unavailable, "text-to-speech returned no audio")
        return base64.b64decode(audios[0])

    async def health(self) -> Health:
        try:
            self._key()
        except ProviderError as e:
            return Health(self.name, "cloud", False, f"{e.kind}: {e.message}")
        return Health(self.name, "cloud", True, "key present (no free health endpoint)")

    async def aclose(self) -> None:
        await self._client.aclose()


class SttStream:
    """One realtime STT session. Use as `async with speech.stream() as s:`; `send()` PCM16 chunks,
    `speech_end()` when push-to-talk is released, iterate `events()` until `final` (or `end`)."""

    def __init__(self, url: str, key: Any) -> None:
        self._url = url
        self._key = key
        self._ws: ClientConnection | None = None
        self.opened_at = 0.0
        self.session_id: str | None = None

    async def __aenter__(self) -> SttStream:
        try:
            self._ws = await connect(
                self._url,
                additional_headers={"API-Subscription-Key": self._key()},
                open_timeout=10,
                max_size=4 * 1024 * 1024,
            )
        except InvalidStatus as e:
            status = e.response.status_code
            kind = ErrorKind.auth if status in (401, 403) else ErrorKind.unavailable
            raise ProviderError(NAME, kind, f"realtime STT handshake: HTTP {status}", status=status) from None
        except (OSError, TimeoutError) as e:
            raise ProviderError(
                NAME, ErrorKind.unavailable, f"realtime STT connect: {type(e).__name__}"
            ) from None
        self.opened_at = time.monotonic()
        await self._send({"event": "speech_start"})
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._send({"event": "end"})
            with contextlib.suppress(Exception):
                await self._ws.close()

    async def _send(self, msg: dict[str, Any]) -> None:
        assert self._ws is not None
        try:
            await self._ws.send(json.dumps(msg))
        except ConnectionClosed as e:
            raise _ws_close_error(e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else "") from None

    async def send(self, pcm16: bytes) -> None:
        await self._send({"event": "audio_input", "audio": base64.b64encode(pcm16).decode()})

    async def speech_end(self) -> None:
        """Push-to-talk released: finalize now (manual endpointing)."""
        await self._send({"event": "speech_end"})
        await self._send({"event": "flush"})

    async def events(self) -> AsyncIterator[SttEvent]:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                now = time.monotonic()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                ev = _parse_event(msg, now)
                if ev is None:
                    continue
                if ev.kind == "begin":
                    self.session_id = ev.detail or None
                yield ev
                if ev.kind == "end" or (ev.kind == "error" and ev.fatal):
                    return
        except ConnectionClosed as e:
            if e.rcvd is not None and e.rcvd.code not in (1000, 1001):
                raise _ws_close_error(e.rcvd.code, e.rcvd.reason) from None


def _parse_event(msg: dict[str, Any], now: float) -> SttEvent | None:
    ev = str(msg.get("event") or msg.get("type") or "")
    data = msg.get("data") if isinstance(msg.get("data"), dict) else msg
    assert isinstance(data, dict)
    idx = data.get("utterance_idx")
    if ev == "transcript.partial":
        return SttEvent("partial", str(data.get("text") or ""), data.get("language"), None, idx, now)
    if ev == "transcript.final":
        return SttEvent(
            "final",
            str(data.get("text") or ""),
            data.get("language"),
            data.get("language_confidence"),
            idx,
            now,
        )
    if ev == "vad.speech_start":
        return SttEvent("speech_start", utterance_idx=idx, t=now)
    if ev == "vad.speech_end":
        return SttEvent("speech_end", utterance_idx=idx, t=now)
    if ev == "session.begin":
        return SttEvent("begin", t=now, detail=str(data.get("request_id") or ""))
    if ev == "session.end":
        return SttEvent("end", t=now)
    if ev == "error":
        return SttEvent(
            "error",
            t=now,
            detail=f"{data.get('code')}: {data.get('message')}",
            fatal=bool(data.get("is_fatal")),
        )
    return None


async def stream_file(
    speech: SarvamSpeech, pcm16: bytes, *, chunk_ms: int = 100, realtime: bool = True, **kw: Any
) -> tuple[list[SttEvent], float]:
    """Stream a whole PCM16 16 kHz buffer as push-to-talk would (fixtures, tests). Returns the events and
    the monotonic time the last audio chunk was sent (speech end)."""
    chunk = 16000 * 2 * chunk_ms // 1000
    events: list[SttEvent] = []
    async with speech.stream(**kw) as s:

        async def reader() -> None:
            async for ev in s.events():
                events.append(ev)
                if ev.kind in ("final", "end"):
                    return

        task = asyncio.create_task(reader())
        for i in range(0, len(pcm16), chunk):
            await s.send(pcm16[i : i + chunk])
            if realtime:
                await asyncio.sleep(chunk_ms / 1000)
        sent_at = time.monotonic()
        await s.speech_end()
        try:
            await asyncio.wait_for(task, 15)
        except TimeoutError:
            task.cancel()
    return events, sent_at
