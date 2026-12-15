"""Voice (S7): control phrases, the L0 loop over IPC with a fake STT stream, speech output, Sarvam parsing."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from websockets.asyncio.client import connect

from voxos_brain.config import Config
from voxos_brain.ipc.codec import encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.sarvam import SarvamSpeech, SttEvent, _parse_event
from voxos_brain.providers.secrets import SecretStore
from voxos_brain.voice.control import canonical, is_whole_phrase, match
from voxos_brain.voice.loop import Utterance, VoiceLoop
from voxos_brain.voice.speaker import Speaker, language_of


# ----------------------------------------------------------------- control phrases
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Ruko.", "stop"),
        ("रुको।", "stop"),
        ("Top.", "stop"),  # the measured mishearing of a short "stop"
        ("बस।", "stop"),
        ("Bass.", "stop"),
        ("stop the timer", "stop"),
        ("1 SECOND.", "pause"),
        ("एक सेकंड", "pause"),
        ("Aage badho.", "resume"),
        ("आगे बढ़ो।", "resume"),
        ("nahi, dusra wala", "reject"),
        ("No, the other one.", "reject"),
        ("हाँ", "yes"),
        ("theek hai", "yes"),
        ("नहीं", "no"),
    ],
)
def test_control_phrases(text: str, kind: str) -> None:
    m = match(text)
    assert m is not None and m.kind == kind, (text, canonical(text), m)


@pytest.mark.parametrize(
    "text", ["aaj stop nahi karna", "Open the client list", "Settings mein jaake volume 30 karo"]
)
def test_not_control(text: str) -> None:
    assert match(text, allow=frozenset({"stop", "pause"})) is None


def test_allow_and_extra_words() -> None:
    assert match("chalo settings kholo", allow=frozenset({"resume"}), max_extra_words=1) is None
    assert match("chalo", allow=frozenset({"resume"}), max_extra_words=1) is not None
    assert match("haan", allow=frozenset({"stop"})) is None
    assert is_whole_phrase("ruko") and not is_whole_phrase("ruko yaar abhi")


# ----------------------------------------------------------------- Sarvam parsing + errors
def test_parse_stream_events() -> None:
    p = _parse_event({"event": "transcript.partial", "utterance_idx": 0, "text": "रुक"}, 1.0)
    assert p is not None and p.kind == "partial" and p.text == "रुक"
    f = _parse_event(
        {"event": "transcript.final", "text": "रुको।", "language": "hi-IN", "language_confidence": 1.0}, 2.0
    )
    assert f is not None and f.kind == "final" and f.language == "hi-IN"
    e = _parse_event({"event": "error", "code": "chunk_too_large", "is_fatal": True, "message": "x"}, 3.0)
    assert e is not None and e.fatal and "chunk_too_large" in e.detail
    assert _parse_event({"event": "pong"}, 4.0) is None


class _Secrets(SecretStore):
    def __init__(self, key: str | None) -> None:
        self.key = key

    def get(self, name: str) -> str | None:
        return self.key


def _speech(handler: Any, key: str | None = "k") -> SarvamSpeech:
    return SarvamSpeech(_Secrets(key), transport=httpx.MockTransport(handler))


async def test_tts_and_rest_stt_requests() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/text-to-speech":
            return httpx.Response(
                200, json={"request_id": "r", "audios": [base64.b64encode(b"RIFFwav").decode()]}
            )
        return httpx.Response(
            200, json={"transcript": "रुको।", "language_code": "hi-IN", "language_probability": 1.0}
        )

    sp = _speech(handler)
    assert await sp.synthesize("Ho gaya", language="mixed") == b"RIFFwav"
    body = json.loads(seen[0].content)
    assert (
        body["language_code"] == "hi-IN"
        and body["model"] == "bulbul:v3"
        and body["output_audio_codec"] == "wav"
    )
    assert seen[0].headers["api-subscription-key"] == "k"
    t = await sp.transcribe(b"RIFF....", language="auto")
    assert t.text == "रुको।" and b"unknown" in seen[1].content and b"codemix" in seen[1].content
    await sp.aclose()


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (403, {"error": {"code": "invalid_api_key_error", "message": "bad"}}, ErrorKind.auth),
        (402, {"error": {"code": "insufficient_quota_error", "message": "no"}}, ErrorKind.quota),
        (429, {"error": {"code": "rate_limit_exceeded_error", "message": "slow"}}, ErrorKind.rate_limit),
        (503, {}, ErrorKind.unavailable),
        (400, {"error": {"message": "bad speaker"}}, ErrorKind.bad_request),
    ],
)
async def test_sarvam_errors(status: int, body: dict[str, Any], kind: ErrorKind) -> None:
    sp = _speech(lambda req: httpx.Response(status, json=body))
    with pytest.raises(ProviderError) as e:
        await sp.synthesize("x", language="hi-IN")
    assert e.value.kind == kind
    await sp.aclose()


async def test_missing_key() -> None:
    sp = _speech(lambda req: httpx.Response(200), key=None)
    with pytest.raises(ProviderError) as e:
        await sp.synthesize("x", language="hi-IN")
    assert e.value.kind == ErrorKind.missing_key
    await sp.aclose()


# ----------------------------------------------------------------- L0 loop over IPC with a fake stream
class FakeStream:
    def __init__(self, script: list[SttEvent]) -> None:
        self.script = script
        self.sent: list[bytes] = []
        self.ended = asyncio.Event()

    async def __aenter__(self) -> FakeStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def send(self, pcm: bytes) -> None:
        self.sent.append(pcm)

    async def speech_end(self) -> None:
        self.ended.set()

    async def events(self) -> AsyncIterator[SttEvent]:
        for ev in self.script:
            if ev.kind == "final":
                await self.ended.wait()
            yield ev


class FakeSpeech:
    def __init__(self, script: list[SttEvent]) -> None:
        self.stream_obj = FakeStream(script)

    def stream(self, **kw: Any) -> FakeStream:
        return self.stream_obj


async def _drive(
    home: Path, script: list[SttEvent], kinds: frozenset[Any]
) -> tuple[list[Any], list[str], list[dict[str, Any]], FakeSpeech]:
    home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), home / "ipc.json")
    await srv.start()
    commands: list[Any] = []
    controls: list[str] = []
    speech = FakeSpeech(script)
    done = asyncio.Event()

    async def on_command(u: Utterance) -> None:
        commands.append(u.final)
        done.set()

    async def on_control(u: Utterance, m: Any) -> None:
        controls.append(m.kind)
        done.set()

    VoiceLoop(
        srv,
        speech,  # type: ignore[arg-type]
        Config(),
        on_command=on_command,
        on_control=on_control,
        control_kinds=lambda: kinds,
    )
    ws = await connect(
        f"ws://127.0.0.1:{srv.port}/", additional_headers={"Authorization": f"Bearer {srv._token}"}
    )
    received: list[dict[str, Any]] = []

    async def reader() -> None:
        async for raw in ws:
            received.append(json.loads(raw))

    rt = asyncio.create_task(reader())
    await srv.wait_for_client(2)
    await ws.send(encode("voice.event", {"event": "ptt_start", "utterance_id": "u1"}))
    for i in range(3):
        frame = {
            "seq": i,
            "sample_rate": 16000,
            "pcm16_b64": base64.b64encode(b"\x00\x01" * 800).decode(),
            "utterance_id": "u1",
        }
        await ws.send(encode("audio.frame", frame))
    await ws.send(encode("voice.event", {"event": "ptt_end", "utterance_id": "u1"}))
    await asyncio.wait_for(done.wait(), 3)
    await asyncio.sleep(0.05)
    rt.cancel()
    await ws.close()
    await srv.stop()
    return commands, controls, received, speech


async def test_final_transcript_becomes_a_command(voxos_home: Path) -> None:
    script = [SttEvent("partial", "Settings"), SttEvent("final", "Settings में जाके volume 30 करो", "hi-IN")]
    commands, controls, received, speech = await _drive(voxos_home, script, frozenset())
    assert commands == ["Settings में जाके volume 30 करो"] and not controls
    assert len(speech.stream_obj.sent) == 3 and speech.stream_obj.ended.is_set()
    types = [m["type"] for m in received]
    assert "ui.state" in types and "earcon" in types
    captions = [m["payload"].get("caption_partial") for m in received if m["type"] == "ui.state"]
    assert "Settings" in captions


async def test_stop_on_partial_during_a_run(voxos_home: Path) -> None:
    script = [SttEvent("partial", "रुक"), SttEvent("final", "रुको।", "hi-IN")]
    commands, controls, _, _ = await _drive(voxos_home, script, frozenset({"stop", "pause", "reject"}))
    assert controls == ["stop"] and not commands  # acted on the partial, the final is not a command


async def test_control_words_are_commands_when_idle(voxos_home: Path) -> None:
    commands, controls, _, _ = await _drive(voxos_home, [SttEvent("final", "Stop.", "en-IN")], frozenset())
    assert commands == ["Stop."] and not controls


# ----------------------------------------------------------------- speech output
class _Srv:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    async def broadcast(self, t: str, payload: Any, **kw: Any) -> None:
        self.sent.append((t, payload))


class _TTS:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.langs: list[str] = []

    async def synthesize(self, text: str, **kw: Any) -> bytes:
        self.langs.append(kw["language"])
        if self.fail:
            raise ProviderError("sarvam", ErrorKind.quota, "no credit")
        return b"RIFF"


async def test_speaker_cloud_then_local_fallback_and_silence() -> None:
    srv = _Srv()
    sp = Speaker(srv, _TTS(False), Config())  # type: ignore[arg-type]
    assert await sp.say("Done.") is None and not srv.sent  # adds nothing over the earcon
    await sp.say("The name is Zoya.")
    msg = srv.sent[-1][1]
    assert msg.audio_b64 == base64.b64encode(b"RIFF").decode() and msg.audio_format.value == "wav"
    bad = Speaker(srv, _TTS(True), Config())  # type: ignore[arg-type]
    await bad.say("Naam Zoya hai.")
    fallback = srv.sent[-1][1]
    assert fallback.audio_b64 is None and fallback.text == "Naam Zoya hai." and bad.last_error


def test_language_of() -> None:
    assert language_of("hi-IN", "Settings में जाके").value == "mixed"
    assert language_of("hi-IN", "रुको").value == "hi-IN"
    assert language_of("en-IN", "stop").value == "en-IN"


# ----------------------------------------------------------------- S24 voice latency (ADR-0028)
async def _loop_events(home: Path, script: list[SttEvent], detail: str | None) -> tuple[VoiceLoop, list[Any]]:
    """Drives the loop directly (no socket): ptt_start → 3 frames → ptt_end; returns what it broadcast."""
    from voxos_brain.schemas.generated.ipc.audio_frame import AudioFrame
    from voxos_brain.schemas.generated.ipc.voice_event import VoiceEvent

    home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), home / "ipc.json")
    sent: list[Any] = []

    async def broadcast(kind: str, payload: Any, **_: Any) -> None:
        sent.append((kind, payload))

    srv.broadcast = broadcast  # type: ignore[method-assign,assignment]

    async def nothing(*_: Any) -> None:
        return None

    loop = VoiceLoop(
        srv,
        FakeSpeech(script),  # type: ignore[arg-type]
        Config(),
        on_command=nothing,
        on_control=nothing,
        control_kinds=lambda: frozenset(),
    )
    await loop.accept_event(VoiceEvent.model_validate({"event": "ptt_start", "utterance_id": "u1"}))
    for i in range(3):
        b64 = base64.b64encode(b"\x00\x01" * 800).decode()
        await loop.accept_frame(
            AudioFrame.model_validate(
                {"seq": i, "sample_rate": 16000, "pcm16_b64": b64, "utterance_id": "u1"}
            )
        )
    await loop.accept_event(
        VoiceEvent.model_validate({"event": "ptt_end", "utterance_id": "u1", "detail": detail})
    )
    for _ in range(100):
        if loop.history:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    return loop, sent


async def test_the_apps_key_up_ack_time_is_kept(voxos_home: Path) -> None:
    loop, _ = await _loop_events(
        voxos_home, [SttEvent("final", "Notes kholo", "hi-IN")], "injected ack_ms=6.25"
    )
    t = loop.history[-1].timings()
    assert t["ack_ms"] == 6.25 and t["connect_ms"] is not None and t["final_after_release_ms"] is not None


async def test_nothing_understood_after_a_local_heard_says_so(voxos_home: Path) -> None:
    """S24 review: the app said "heard" on key-up; an empty transcript must not end in silence."""
    _, sent = await _loop_events(voxos_home, [SttEvent("final", "   ", "hi-IN")], "ack_ms=5")
    earcons = [p.kind.value for k, p in sent if k == "earcon"]
    hints = [p.hint for k, p in sent if k == "ui.state" and p.hint]
    assert earcons == ["error"] and any("didn't catch" in h for h in hints)
