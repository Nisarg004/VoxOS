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


# ----------------------------------------------------------------- hands-free during a run (S8, ADR-0010)
LONG_TASK = "Fill name Neha Gupta, email neha@gupta.example and category Firm in the form"


def speech_end_ms(wav: bytes, margin_db: float = 20.0) -> float:
    """Where the spoken word ends in a clip: the last 20 ms frame within `margin_db` of the loudest frame."""
    import math
    import struct

    w = wave.open(io.BytesIO(wav))
    pcm = w.readframes(w.getnframes())
    s = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    frames = [s[i : i + 320] for i in range(0, len(s) - 319, 320)]
    db = [20 * math.log10(max(1e-9, math.sqrt(sum(x * x for x in f) / 320) / 32768)) for f in frames]
    peak = max(db)
    last = max(i for i, d in enumerate(db) if d > peak - margin_db)
    return (last + 1) * 20.0


def _hid_idle_s() -> float:
    import re
    import subprocess

    out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True).stdout
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else 99.0


async def _hands_free_trial(clip: Path, end_ms: float, home: Path) -> dict[str, Any]:
    """`_trial_once`, re-run (up to 3 times) when real input paused it (takeover: not VoxOS's doing)."""
    for attempt in range(4):
        t0 = time.monotonic()
        while _hid_idle_s() < 3.0 and time.monotonic() - t0 < 120:  # noqa: ASYNC110 (waiting for the human)
            await asyncio.sleep(0.5)
        r = await _trial_once(clip, end_ms, home / f"a{attempt}")
        if "takeover" not in (r.get("message") or ""):
            r["takeover_reruns"] = attempt
            return r
    return r


async def _trial_once(clip: Path, end_ms: float, home: Path) -> dict[str, Any]:
    """Runs LONG_TASK; when the bench records its first action, injects `clip` hands-free (SIGUSR1)."""
    import signal

    _bench("reset", {"variant": "A", "seed": 0, "screen": "form"})
    t_reset = time.monotonic()  # bench event t_ms are measured from its reset (± the HTTP round trip)
    cfg = Config(timeouts=Timeouts(preview_ms=150))
    env = {"VOXOS_HANDSFREE_INJECT": str(clip), "VOXOS_PTT_HOTKEY": "off", "VOXOS_MIC": "off"}
    out: dict[str, Any] = {}
    t_start = time.monotonic()
    async with attached_app(env=env, keep_logs=home / "app.jsonl") as server:
        svc = VoiceService(server, cfg, bundle_id="com.voxos.bench", home=home)
        try:
            session = await svc._runner()
            session.runner._set_app("com.voxos.bench")
            svc.task = asyncio.create_task(svc._run(session, LONG_TASK))
            t_sig = None
            t0 = time.monotonic()
            while not svc.task.done() and time.monotonic() - t0 < 90:
                if t_sig is None and _bench("state")["events"]:
                    assert server.attached_pid is not None
                    os.kill(server.attached_pid, signal.SIGUSR1)
                    t_sig = time.monotonic()
                await asyncio.sleep(0.02)
            res = await svc.task if svc.task.done() else None
            hf = [u for u in svc.loop.history if u.hands_free]
        finally:
            await svc.aclose()
    idle_end = _hid_idle_s()
    events = _bench("state")["events"]
    if t_sig is None:
        return {"message": res.message if res else None, "status": res.status.value if res else None}
    word_end = t_sig + end_ms / 1000
    ev_times = [(e["id"], t_reset + e["t_ms"] / 1000) for e in events]
    after = [(i, round((t - word_end) * 1000)) for i, t in ev_times if t > t_sig]
    u = hf[0] if hf else None
    out = {
        "status": res.status.value if res else None,
        "outcome": res.outcome if res else None,
        "message": res.message if res else None,
        "events_after_signal_ms_from_word_end": after,
        "last_event_ms_from_word_end": round((max(t for _, t in ev_times) - word_end) * 1000),
        "hold_seen_ms_from_signal": round((u.started - t_sig) * 1000) if u else None,
        "held": u.held if u else None,
        "transcript": u.final if u else None,
        "control": u.control.kind if u and u.control else None,
        "decision_ms_from_word_end": round((u.control_at - word_end) * 1000) if u and u.control_at else None,
        "verdict": u.verdict if u else None,
        "state": {k: v for k, v in _bench("state")["state"].items() if k.startswith("form.")},
        # Real keyboard/mouse input during the trial (it trips takeover and can pre-empt the hold).
        "human_input_during_trial": idle_end < time.monotonic() - t_start,
        "app_guard_log": _guard_lines(home / "app.jsonl"),
    }
    print(json.dumps(out, ensure_ascii=False))
    return out


def _guard_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    keep = ("hold", "takeover", "guard", "listen", "hands.stopped", "hands.refused")
    lines = []
    for raw in path.read_text().splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        text = f"{rec.get('category', '')}:{rec.get('message', rec.get('msg', ''))}"
        if any(k in raw for k in keep):
            rest = {k: v for k, v in rec.items() if k not in ("ts", "level")}
            lines.append(f"{text} {json.dumps(rest)[:160]}")
    return lines[-12:]


async def _clip(real_keys: SecretStore, text: str, path: Path) -> float:
    speech = SarvamSpeech(real_keys)
    wav = await speech.synthesize(text, language="hi-IN", sample_rate=16000)
    await speech.aclose()
    await asyncio.to_thread(path.write_bytes, wav)
    return speech_end_ms(wav)


async def test_ruko_stops_a_run_within_300_ms(real_keys: SecretStore, tmp_path: Path) -> None:
    """PRD Phase 3 gate: "ruko" stops within 300 ms of the word ending (local VAD hold; ADR-0010)."""
    try:
        _bench("health")
    except OSError:
        pytest.skip("start bench-native first")
    clip = tmp_path / "ruko.wav"
    end_ms = await _clip(real_keys, "रुको", clip)
    trials = int(os.environ.get("VOXOS_RUKO_TRIALS", "5"))
    results = [await _hands_free_trial(clip, end_ms, tmp_path / f"t{n}") for n in range(trials)]
    lat = sorted(r["last_event_ms_from_word_end"] for r in results)
    print(json.dumps({"word_end_in_clip_ms": end_ms, "last_event_from_word_end_ms": lat}))
    for r in results:
        assert r["held"] is True and r["control"] == "stop", r
        assert r["status"] == "paused" and r["outcome"] == "paused", r  # stopped (cancelled by the service)
        assert r["last_event_ms_from_word_end"] <= 300, r


async def test_chatter_during_a_run_is_released(real_keys: SecretStore, tmp_path: Path) -> None:
    """Speech that isn't a control phrase holds the run only until the words are known, then it continues."""
    try:
        _bench("health")
    except OSError:
        pytest.skip("start bench-native first")
    clip = tmp_path / "chatter.wav"
    end_ms = await _clip(real_keys, "कल की मीटिंग कितने बजे है", clip)
    r = await _hands_free_trial(clip, end_ms, tmp_path / "c")
    assert r["held"] is True and r["control"] is None and r["verdict"] == "release", r
    assert r["status"] == "done", r
    assert r["state"]["form.name"] == "Neha Gupta" and r["state"]["form.category"] == "Firm", r
