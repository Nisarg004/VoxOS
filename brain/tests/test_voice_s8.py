"""Voice S8 (ADR-0010): spoken answers, read-back, hands-free utterances and hold verdicts, voice answers."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from voxos_brain.config import Config
from voxos_brain.providers.sarvam import SttEvent
from voxos_brain.schemas.generated.common import Language, Risk
from voxos_brain.schemas.generated.ipc.audio_frame import AudioFrame
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceOption, ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffReason, HandoffRequest
from voxos_brain.schemas.generated.ipc.voice_event import VoiceEvent, VoiceEventKind
from voxos_brain.voice.answers import choice_answer, confirm_answer, handoff_answer
from voxos_brain.voice.control import ControlMatch
from voxos_brain.voice.loop import Utterance, VoiceLoop
from voxos_brain.voice.readback import spoken
from voxos_brain.voice.service import VoiceConversation, confirm_speech
from voxos_brain.voice.speaker import Speaker


# ----------------------------------------------------------------- answers
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("हाँ", "yes"),
        ("Haan, kar do.", "yes"),
        ("Yes.", "yes"),
        ("नहीं", "no"),
        ("No.", "no"),
        ("ruko", "cancel"),
        ("Cancel.", "cancel"),
        ("haan nahi", "unclear"),  # contradiction never counts as yes
        ("Settings kholo", "unclear"),
        ("", "unclear"),
    ],
)
def test_confirm_answer(text: str, kind: str) -> None:
    assert confirm_answer(text).kind == kind


LABELS = ["Company", "Firm", "Individual", "None of these: stop"]


@pytest.mark.parametrize(
    ("text", "kind", "index"),
    [
        ("पहला", "choice", 0),
        ("Doosra wala.", "choice", 1),
        ("दूसरा वाला", "choice", 1),
        ("nahi, dusra wala", "choice", 1),
        ("The second one.", "choice", 1),
        ("Option 3", "choice", 2),
        ("Firm", "choice", 1),
        ("Individual wala", "choice", 2),
        ("koi nahi", "cancel", None),
        ("कोई नहीं।", "cancel", None),
        ("Ruko.", "cancel", None),
        ("kar do", "unclear", None),  # "do" is not "two"
        ("mausam kaisa hai", "unclear", None),
    ],
)
def test_choice_answer(text: str, kind: str, index: int | None) -> None:
    a = choice_answer(text, LABELS)
    assert (a.kind, a.index) == (kind, index), text


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("हो गया", "done"),
        ("Ho gaya.", "done"),
        ("Done.", "done"),
        ("ruko", "cancel"),
        ("password kya hai", "unclear"),
    ],
)
def test_handoff_answer(text: str, kind: str) -> None:
    assert handoff_answer(text).kind == kind


# ----------------------------------------------------------------- read-back
@pytest.mark.parametrize(
    ("label", "value", "out"),
    [
        ("Amount", "12,500", "1 2 5 0 0 rupees"),
        ("Value", "₹ 1,250.50", "1 2 5 0 point 5 0 rupees"),
        ("GSTIN", "27ABCDE1234F1Z5", "2 7, A B C D E 1 2 3 4 F, 1 Z 5"),
        ("PAN", "abcde1234f", "A B C D E, 1 2 3 4, F"),
        ("Phone", "+91 98765 43210", "plus 91, 9 8 7 6 5, 4 3 2 1 0"),
        ("Recipient", "Asha Traders", "Asha Traders"),
        ("Card", "[[CARD_1]]", "saved card"),
        ("Count", "5", "5"),  # not money, not a long digit run: as is
    ],
)
def test_readback_spoken(label: str, value: str, out: str) -> None:
    assert spoken(label, value) == out


def test_confirm_speech_reads_back_and_asks() -> None:
    req = ConfirmRequest(
        request_id="c1",
        title="Submit the payment",
        risk=Risk.high,
        readback=[
            ReadbackField(label="Action", value="Submit the payment"),
            ReadbackField(label="Amount", value="12,500", spoken="1 2 5 0 0 rupees"),
        ],
    )
    s = confirm_speech(req, hindi=True)
    assert (
        s.startswith("Submit the payment.")
        and "Amount: 1 2 5 0 0 rupees." in s
        and s.endswith("Haan ya nahi.")
    )


# ----------------------------------------------------------------- fakes
class FakeServer:
    def __init__(self) -> None:
        self.handlers: dict[str, Callable[..., Awaitable[None]]] = {}
        self.sent: list[tuple[str, Any]] = []

    def on(self, t: str, h: Callable[..., Awaitable[None]]) -> None:
        self.handlers[t] = h

    async def broadcast(self, t: str, payload: Any, **kw: Any) -> None:
        self.sent.append((t, payload))

    async def event(self, **kw: Any) -> None:
        await self.handlers["voice.event"](SimpleNamespace(payload=VoiceEvent(**kw)), None)

    async def frame(self, uid: str) -> None:
        f = AudioFrame(
            seq=1, sample_rate=16000, pcm16_b64=base64.b64encode(b"\x00\x01" * 800).decode(), utterance_id=uid
        )
        await self.handlers["audio.frame"](SimpleNamespace(payload=f), None)

    def of(self, t: str) -> list[Any]:
        return [p for (k, p) in self.sent if k == t]


class Stream:
    def __init__(self, script: list[SttEvent]) -> None:
        self.script = script
        self.ended = asyncio.Event()

    async def __aenter__(self) -> Stream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def send(self, pcm: bytes) -> None:
        return None

    async def speech_end(self) -> None:
        self.ended.set()

    async def events(self) -> AsyncIterator[SttEvent]:
        for ev in self.script:
            if ev.kind in ("final", "error"):
                await self.ended.wait()
            yield ev


class Speech:
    def __init__(self, *scripts: list[SttEvent]) -> None:
        self.scripts = list(scripts)

    def stream(self, **kw: Any) -> Stream:
        return Stream(self.scripts.pop(0))


async def _hands_free(
    script: list[SttEvent], kinds: frozenset[Any], *, held: bool = True
) -> tuple[FakeServer, list[str], list[str]]:
    srv = FakeServer()
    controls: list[str] = []
    heard: list[str] = []
    loop: VoiceLoop

    async def on_command(u: Utterance) -> None:
        raise AssertionError("hands-free speech must never start a task")

    async def on_control(u: Utterance, m: ControlMatch) -> None:
        controls.append(m.kind)
        await loop.hold("pause", u, "stop", force=True)

    async def on_hands_free(u: Utterance) -> None:
        heard.append(u.final or "")

    loop = VoiceLoop(
        srv,  # type: ignore[arg-type]
        Speech(script),  # type: ignore[arg-type]
        Config(),
        on_command=on_command,
        on_control=on_control,
        control_kinds=lambda: kinds,
        on_hands_free=on_hands_free,
    )
    await srv.event(
        event=VoiceEventKind.speech_start, utterance_id="h1", hands_free=True, held=held, t_ms=10.0
    )
    await srv.frame("h1")
    await srv.event(event=VoiceEventKind.speech_end, utterance_id="h1", hands_free=True, t_ms=900.0)
    for _ in range(100):
        if not loop.active:
            break
        await asyncio.sleep(0.01)
    return srv, controls, heard


RUN = frozenset({"stop", "pause", "reject"})


async def test_chatter_during_a_run_releases_the_hold() -> None:
    srv, controls, heard = await _hands_free([SttEvent("final", "kal meeting kab hai", "hi-IN")], RUN)
    holds = srv.of("voice.hold")
    assert [h.action.value for h in holds] == ["release"] and holds[0].utterance_id == "h1"
    assert not controls and heard == ["kal meeting kab hai"]


async def test_ruko_on_a_partial_pauses_once() -> None:
    srv, controls, _ = await _hands_free([SttEvent("partial", "रुक"), SttEvent("final", "रुको।", "hi-IN")], RUN)
    assert controls == ["stop"]
    assert [h.action.value for h in srv.of("voice.hold")] == ["pause"]


async def test_unintelligible_speech_pauses_safely() -> None:
    srv, controls, _ = await _hands_free([SttEvent("error", detail="timeout", fatal=True)], RUN)
    assert not controls and [h.action.value for h in srv.of("voice.hold")] == ["pause"]


async def test_silence_releases() -> None:
    srv, _, heard = await _hands_free([SttEvent("final", "", "hi-IN")], RUN)
    assert [h.action.value for h in srv.of("voice.hold")] == ["release"] and not heard


async def test_unheld_utterance_gets_no_verdict() -> None:
    srv, _, heard = await _hands_free([SttEvent("final", "haan", "hi-IN")], frozenset(), held=False)
    assert not srv.of("voice.hold") and heard == ["haan"]


# ----------------------------------------------------------------- spoken answers resolve the request
def _conversation() -> tuple[FakeServer, VoiceConversation]:
    srv = FakeServer()
    cfg = Config()
    sp = Speaker(srv, None, cfg)  # type: ignore[arg-type]
    sp.language = Language.mixed
    conv = VoiceConversation(srv, sp, cfg)  # type: ignore[arg-type]
    return srv, conv


async def _answer_when_pending(conv: VoiceConversation, *texts: str) -> None:
    for _ in range(200):
        if conv.pending is not None:
            break
        await asyncio.sleep(0.005)
    for t in texts:
        await conv.answer(t)


async def test_voice_yes_confirms_and_unclear_reprompts_once() -> None:
    srv, conv = _conversation()
    req = ConfirmRequest(request_id="c1", title="Save the form", risk=Risk.high, readback=[], timeout_ms=3000)
    ok, _ = await asyncio.gather(
        conv.confirm(req, task_id="t"), _answer_when_pending(conv, "kya?", "pata nahi kya", "haan")
    )
    assert ok is True and conv.pending is None
    spoken_texts = [p.text for p in srv.of("speak")]
    assert spoken_texts.count("Haan ya nahi?") == 1  # one re-prompt only
    assert [a["taken_as"] for a in conv.answers] == ["unclear", "unclear", "yes"]


async def test_voice_no_and_timeout_cancel() -> None:
    _, conv = _conversation()
    req = ConfirmRequest(request_id="c2", title="Delete", risk=Risk.high, readback=[], timeout_ms=3000)
    no, _ = await asyncio.gather(conv.confirm(req, task_id="t"), _answer_when_pending(conv, "nahi"))
    assert no is False
    late = ConfirmRequest(request_id="c3", title="Delete", risk=Risk.high, readback=[], timeout_ms=50)
    assert await conv.confirm(late, task_id="t") is False  # timeout = cancel, never yes


async def test_voice_choice_and_handoff() -> None:
    _, conv = _conversation()
    req = ChoiceRequest(
        request_id="ch1",
        question="Which one?",
        options=[ChoiceOption(id="a", label="Company"), ChoiceOption(id="b", label="Firm")],
    )
    picked, _ = await asyncio.gather(conv.choose(req, task_id="t"), _answer_when_pending(conv, "doosra wala"))
    assert picked == "b"
    h = HandoffRequest(
        request_id="h1", reason=HandoffReason.secure_field, message="Please type the password."
    )
    done, _ = await asyncio.gather(conv.handoff(h, task_id="t"), _answer_when_pending(conv, "हो गया"))
    assert done is True


async def test_question_toggles_listening() -> None:
    _, conv = _conversation()
    seen: list[bool] = []

    async def on_q(open_: bool) -> None:
        seen.append(open_)

    conv.on_question = on_q
    req = ConfirmRequest(request_id="c4", title="Save", risk=Risk.high, readback=[], timeout_ms=3000)
    await asyncio.gather(conv.confirm(req, task_id="t"), _answer_when_pending(conv, "yes"))
    assert seen == [True, False]


def test_spoken_devanagari_values_get_a_script_rule() -> None:
    import dataclasses

    from voxos_brain.brain.normalizer import normalize

    n = normalize("नाम में आशा Traders लिखो")
    assert "SPOKEN" not in n.for_planner()  # typed text keeps its script
    assert "Asha Traders" in dataclasses.replace(n, spoken=True).for_planner()
