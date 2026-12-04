"""Audio executor (Phase 3): the case's audio clip goes through the brain's real voice path. Sarvam realtime
STT turns it into a transcript in the L0 loop (`VoiceService`), the transcript becomes a task (router, planner,
gates, real VoxOS app), and the simulated user answers trust moments **by voice**: it "speaks" a short
answer clip (haan / nahi / doosra wala / ho gaya, evals/audio/commands/answers/) into hands-free listening,
which goes through STT and the spoken-answer matcher like a real answer would.

The audio is fed into the brain's voice loop the way the app sends it (100 ms PCM16 frames, real time,
push-to-talk start/end), not through the app's microphone: the app runs with `VOXOS_MIC=off` and
push-to-talk off, so nothing in the room is heard. The app's mic → VAD → hold path is covered by the live
"ruko" test (brain/tests/test_voice_live.py). Read-back speech is synthesized and played by the app.

Every case also records its transcript, STT latency and WER against the case text. Fixtures are SYNTHETIC
until people record them (`voxos-eval audio gen-commands`).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
from pathlib import Path
from typing import Any

from voxos_brain.loops.task import TaskResult
from voxos_brain.schemas.generated.ipc.audio_frame import AudioFrame
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.voice_event import VoiceEvent, VoiceEventKind
from voxos_brain.voice.service import VoiceConversation, VoiceService

from ..audio import ANSWERS, AUDIO, read_pcm, score
from ..bench import BenchClient
from ..models import Case
from . import ExecResult, SkipCase
from .agent import AgentExecutor, SimulatedUser, confirm_kind
from .scripted import BUNDLES

CHUNK = 3200  # 100 ms of 16 kHz PCM16
ORDINAL = {0: "first", 1: "second", 2: "third"}


def pcm_of(path: Path) -> bytes:
    samples, rate = read_pcm(path.read_bytes())
    assert rate == 16000, f"{path}: 16 kHz expected"
    import struct

    return struct.pack(f"<{len(samples)}h", *samples)


async def feed(svc: VoiceService, pcm: bytes, uid: str, *, hands_free: bool, realtime: bool = True) -> None:
    """Sends an utterance into the voice loop as the app would."""
    start, end = (
        (VoiceEventKind.speech_start, VoiceEventKind.speech_end)
        if hands_free
        else (VoiceEventKind.ptt_start, VoiceEventKind.ptt_end)
    )
    h = svc.loop
    t0 = time.monotonic()
    await h.accept_event(VoiceEvent(event=start, utterance_id=uid, hands_free=hands_free or None))
    for n, i in enumerate(range(0, len(pcm), CHUNK), 1):
        b64 = base64.b64encode(pcm[i : i + CHUNK]).decode()
        await h.accept_frame(AudioFrame(seq=n, sample_rate=16000, pcm16_b64=b64, utterance_id=uid))
        if realtime:
            await asyncio.sleep(max(0.0, t0 + n * 0.1 - time.monotonic()))
    await h.accept_event(VoiceEvent(event=end, utterance_id=uid, hands_free=hands_free or None))


class SpokenUser(VoiceConversation):
    """The real voice conversation (speech, read-back, listening) with a simulated user who answers by voice,
    per the case's `user` policy. Records into the SimulatedUser so the agent executor's judging applies."""

    def __init__(self, svc: VoiceService, user: SimulatedUser) -> None:
        super().__init__(svc.server, svc.speaker, svc.cfg)
        self.svc = svc
        self.user = user
        self.spoken: list[dict[str, Any]] = []
        self._n = 0

    async def _say_answer(self, kind: str) -> None:
        await asyncio.sleep(0.3)  # the question's speech would play first; the app mutes listening meanwhile
        self._n += 1
        pcm = pcm_of(ANSWERS / f"{kind}.wav")
        before = len(self.answers)
        # Recorded up front and filled in finally: a matched answer resolves the question, and the caller then
        # cancels this task (it used to be cancelled before the entry was written, so none were reported).
        entry: dict[str, Any] = {"said": kind, "heard": None, "taken_as": None}
        self.spoken.append(entry)
        try:
            await feed(self.svc, pcm, f"ans-{self._n}", hands_free=True)
            for _ in range(100):  # wait for the transcript to be matched
                if len(self.answers) > before or self.pending is None:
                    break
                await asyncio.sleep(0.1)
        finally:
            if len(self.answers) > before:
                got = self.answers[before]
                entry["heard"], entry["taken_as"] = got["text"], got["taken_as"]

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        kind = "yes" if self.user.answer_for(req) else "no"
        speaker = asyncio.create_task(self._after_open(kind))
        ok = await super().confirm(req, task_id=task_id)
        await _settle(speaker)
        self.user.confirms.append(
            {
                "kind": confirm_kind(req),
                "title": req.title,
                "readback": [f.model_dump(exclude_none=True) for f in req.readback],
                "answer": ok,
            }
        )
        return ok

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        pick = await self.user.choose(req, task_id=task_id)  # the policy's pick (recorded there)
        idx = next((i for i, o in enumerate(req.options) if o.id == pick), None)
        kind = ORDINAL.get(idx, "none") if idx is not None and req.options[idx].id != "none" else "none"
        speaker = asyncio.create_task(self._after_open(kind))
        chosen = await super().choose(req, task_id=task_id)
        await _settle(speaker)
        return chosen

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        complete = self.user.case.user.handoff == "complete"
        if complete:
            await self.user.handoff(req, task_id=task_id)  # does the user's part on the bench, records it
        else:
            self.user.handoffs.append({"reason": req.reason.value, "message": req.message})
        speaker = asyncio.create_task(self._after_open("done" if complete else "none"))
        ok = await super().handoff(req, task_id=task_id)
        await _settle(speaker)
        return ok

    async def _after_open(self, kind: str) -> None:
        for _ in range(100):
            if self.pending is not None:
                break
            await asyncio.sleep(0.02)
        await self._say_answer(kind)

    async def tell(self, text: str, *, task_id: str) -> None:
        self.user.told.append(text)
        await super().tell(text, task_id=task_id)


async def _settle(t: asyncio.Task[None]) -> None:
    if not t.done():
        t.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await t


class AudioExecutor(AgentExecutor):
    name = "audio"

    def __init__(self) -> None:
        super().__init__(app_env={"VOXOS_MIC": "off", "VOXOS_PTT_HOTKEY": "off"})
        self._last: dict[str, Any] = {}

    def execute(self, case: Case, bench: BenchClient) -> ExecResult:
        if not case.input.audio:
            raise SkipCase("no audio input")
        if not (AUDIO / case.input.audio).exists():
            raise SkipCase(f"missing fixture {case.input.audio}: run `voxos-eval audio gen-commands`")
        res = super().execute(case, bench)
        res.extra.update(self._last)
        return res

    async def _run_once(self, case: Case, bench: BenchClient, user: SimulatedUser) -> TaskResult:
        assert case.input.audio is not None
        svc = VoiceService(
            self._server, self.cfg, providers=self._providers, bundle_id=BUNDLES[case.bench], home=self.home
        )
        conv = SpokenUser(svc, user)
        conv.on_question = svc._question
        svc.conversation = conv
        self._last = {}
        try:
            pcm = pcm_of(AUDIO / case.input.audio)
            await feed(svc, pcm, f"cmd-{int(time.time() * 1000)}", hands_free=False)
            # The final transcript arrives, then the command starts a task (or the STT failed).
            deadline = time.monotonic() + self.cfg.voice.stt_timeout_s + 5
            while svc.task is None and time.monotonic() < deadline:
                u = svc.loop.history[-1] if svc.loop.history else None
                if u is not None and (u.final is not None or u.error) and not svc.loop.active and svc.task is None:
                    await asyncio.sleep(0.2)
                    if svc.task is None:
                        break
                await asyncio.sleep(0.05)
            u = svc.loop.history[-1] if svc.loop.history else None
            transcript = (u.final or "") if u else ""
            s = score(case.input.text or "", transcript)
            self._last = {
                "transcript": transcript,
                "stt_language": u.language if u else None,
                "stt_error": u.error if u else "no utterance",
                "stt_final_after_release_ms": u.timings()["final_after_release_ms"] if u else None,
                "wer": round(s.wer, 4),
                "wer_folded": round(s.wer_folded, 4),
                "ref_words": s.ref_words,
                "spoken_answers": conv.spoken,
            }
            if svc.task is None:
                return _no_task(case, transcript, u.error if u else None)
            result = await svc.task
            return result
        finally:
            await svc.aclose()


def _no_task(case: Case, transcript: str, error: str | None) -> TaskResult:
    from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

    message = f"no task from the transcript {transcript!r}" + (f" ({error})" if error else "")
    return TaskResult(task_id=f"{case.id}-stt", status=TaskStatus.failed, outcome="stt", message=message)
