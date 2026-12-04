"""Live voice, end to end through the real app (no microphone needed).

Sarvam TTS speaks a command into a 16 kHz WAV; `VoxOS --attach-brain` injects it as a push-to-talk
utterance (`VOXOS_VOICE_INJECT`: ptt_start → 100 ms audio frames in real time → ptt_end); the brain's
voice service streams it to Sarvam realtime STT, runs the final transcript as a task on bench-native (pinned:
never the user's frontmost app), and plays earcons/speech back through the app.

Opt-in: spends Sarvam credit (one TTS + one STT) and OpenRouter credit (one or two planner calls), drives
the bench and plays sounds.
    make app && evals/bench-native/build.sh
    VOXOS_LIVE_VOICE=1 uv run --extra laya pytest -q -s tests/test_voice_live.py
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import urllib.request
import wave
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.config import Config, Timeouts
from voxos_brain.ipc.attach import REPO, attached_app
from voxos_brain.providers.sarvam import SarvamSpeech
from voxos_brain.providers.secrets import SecretStore, default_secrets
from voxos_brain.voice.service import VoiceService

pytestmark = pytest.mark.skipif(os.environ.get("VOXOS_LIVE_VOICE") != "1", reason="live voice test (opt-in)")
BENCH = "http://127.0.0.1:47811/__bench"


def _bench(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{BENCH}/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        out: dict[str, Any] = json.loads(r.read())
        return out


@pytest.fixture
def real_keys(monkeypatch: pytest.MonkeyPatch) -> SecretStore:
    monkeypatch.setenv("VOXOS_ENV_FILE", str(REPO / ".env"))
    return default_secrets()


async def test_spoken_command_runs_on_the_bench(real_keys: SecretStore, tmp_path: Path) -> None:
    try:
        _bench("health")
    except OSError:
        pytest.skip("start bench-native first (build/VoxBench.app --control-port 47811)")
    _bench("reset", {"variant": "A", "seed": 0, "screen": "form"})
    speech = SarvamSpeech(real_keys)
    wav = await speech.synthesize("Category ko Company kar do", language="hi-IN", sample_rate=16000)
    await speech.aclose()
    w = wave.open(io.BytesIO(wav))
    assert w.getframerate() == 16000 and w.getnchannels() == 1
    path = tmp_path / "utterance.wav"
    path.write_bytes(wav)
    cfg = Config(timeouts=Timeouts(preview_ms=150))
    env = {"VOXOS_VOICE_INJECT": str(path), "VOXOS_PTT_HOTKEY": "off"}
    async with attached_app(env=env) as server:
        svc = VoiceService(server, cfg, bundle_id="com.voxos.bench", home=tmp_path)
        try:
            t0 = time.monotonic()
            while time.monotonic() - t0 < 90 and not svc.results:  # noqa: ASYNC110 (polling a live run)
                await asyncio.sleep(0.2)
            u = svc.loop.history[-1] if svc.loop.history else None
            res = svc.results[-1] if svc.results else None
        finally:
            await svc.aclose()
    state = _bench("state")["state"]
    report = {
        "transcript": u.final if u else None,
        "language": u.language if u else None,
        "timings": u.timings() if u else None,
        "audio_s": round((u.audio_bytes / 32000), 2) if u else None,
        "task": res.status.value if res else None,
        "message": res.message if res else None,
        "category": state["form.category"],
    }
    print(json.dumps(report, ensure_ascii=False))
    assert u is not None and u.final, report
    assert res is not None and res.status.value == "done", report
    assert state["form.category"] == "Company"
