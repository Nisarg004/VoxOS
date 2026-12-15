"""Voice latency (speed plan S24, SPEED_PLAN §2 / §4.7): spoken fast-path commands through the real app and brain.

    voxos-eval voice-latency [--repeat N]      # spends a little Sarvam credit (TTS once per phrase, STT per run)

Each phrase is spoken once by Sarvam TTS (16 kHz WAV, cached under build/voice-latency), then played into the real
app as a push-to-talk utterance (`VOXOS_VOICE_INJECT`: ptt_start → 100 ms frames in real time → key-up). The brain's
voice service runs it like a spoken command (STT → fast path). Clocks, all from key-up as the brain saw it:
`ack` = the app's own key-up acknowledgement (earcon + Pulse, measured in the app), `stt_final` = Sarvam's final
transcript, `done` = the task verified done. Also `connect` = opening the STT session at key-down. The phrases only
open apps / Settings panes or compute: nothing is changed on the Mac beyond what is in front.
"""

from __future__ import annotations

import asyncio
import json
import math
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PHRASES: list[tuple[str, str, str]] = [  # id, text, TTS language
    ("notes_hi", "Notes kholo", "hi-IN"),
    ("calc_en", "Open Calculator", "en-IN"),
    ("calc_quit_hi", "Calculator band karo", "hi-IN"),  # quits it: the next "Open Calculator" is a real launch
    ("wifi_hi", "Wi-Fi settings kholo", "hi-IN"),
    ("bluetooth_en", "Open Bluetooth settings", "en-IN"),
    ("sound_hi", "Sound settings kholo", "hi-IN"),
    ("math_en", "What is 25 times 4", "en-IN"),
    ("math_hi", "120 divided by 8 kitna hai", "hi-IN"),
    ("downloads_en", "Open downloads folder", "en-IN"),
    ("notes_dev", "नोट्स खोलो", "hi-IN"),
]


# What each transcript must contain to count as heard right (a misheard command is not a pass).
HEARD = {
    "notes_hi": "notes|नोट्स",
    "calc_en": "calculator|कैलकुलेटर",
    "calc_quit_hi": "calculator|कैलकुलेटर",
    "wifi_hi": "wi|वाई",
    "bluetooth_en": "bluetooth|ब्लूटूथ",
    "sound_hi": "sound|साउंड",
    "math_en": "25",
    "math_hi": "120",
    "downloads_en": "download",
    "notes_dev": "notes|नोट्स",
}


def heard_right(pid: str, transcript: str | None) -> bool:
    import re

    return bool(transcript) and re.search(HEARD[pid], transcript or "", re.IGNORECASE) is not None


def _first(lat: dict[str, list[float]], key: str) -> float | None:
    v = lat.get(key) or []
    return v[0] if v else None


def nearest(v: list[float], p: float) -> float | None:
    if not v:
        return None
    s = sorted(v)
    return round(s[max(0, math.ceil(p * len(s)) - 1)], 1)


async def _speak(cache: Path) -> dict[str, Path]:
    from voxos_brain.providers.sarvam import SarvamSpeech
    from voxos_brain.providers.secrets import default_secrets

    cache.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    speech = SarvamSpeech(default_secrets())
    try:
        for pid, text, lang in PHRASES:
            p = cache / f"{pid}.wav"
            if not p.exists():
                p.write_bytes(await speech.synthesize(text, language=lang, sample_rate=16000))
                await asyncio.sleep(1.0)
            out[pid] = p
    finally:
        await speech.aclose()
    return out


async def _one(wav: Path, home: Path) -> dict[str, Any]:
    from voxos_brain.config import Config
    from voxos_brain.ipc.attach import attached_app
    from voxos_brain.voice.service import VoiceService

    env = {"VOXOS_VOICE_INJECT": str(wav), "VOXOS_PTT_HOTKEY": "off"}
    async with attached_app(env=env) as server:
        svc = VoiceService(server, Config(), home=home)
        try:
            t0 = time.monotonic()
            while time.monotonic() - t0 < 40 and not svc.results:
                await asyncio.sleep(0.05)
            u = svc.loop.history[-1] if svc.loop.history else None
            res = svc.results[-1] if svc.results else None
        finally:
            await svc.aclose()
    lat = res.latency_ms if res else {}
    return {
        "transcript": u.final if u else None,
        "timings": u.timings() if u else None,
        "status": res.status.value if res else None,
        "route": res.route_source if res else None,
        "planner_calls": res.planner_calls if res else None,
        "ack_ms": _first(lat, "ack_after_release"),
        "stt_final_ms": _first(lat, "stt_final_after_release"),
        "done_ms": _first(lat, "done_after_release"),
        "connect_ms": (u.timings() if u else {}).get("connect_ms"),
        "message": res.message if res else None,
        "stages": {k: [round(x, 1) for x in v] for k, v in lat.items()},
    }


def _row(svc: Any, res: Any, u: Any) -> dict[str, Any]:
    lat = res.latency_ms if res else {}
    return {
        "transcript": u.final if u else None,
        "status": res.status.value if res else None,
        "route": res.route_source if res else None,
        "planner_calls": res.planner_calls if res else None,
        "ack_ms": _first(lat, "ack_after_release"),
        "stt_final_ms": _first(lat, "stt_final_after_release"),
        "done_ms": _first(lat, "done_after_release"),
        "connect_ms": (u.timings() if u else {}).get("connect_ms"),
        "message": res.message if res else None,
        "stages": {k: [round(x, 1) for x in v] for k, v in lat.items()},
        "audio_bytes": u.audio_bytes if u else None,
    }


async def _warm(plan: list[tuple[str, str, Path]], home: Path) -> list[dict[str, Any]]:
    """One app + brain (as in daily use): a warm-up utterance first (not counted), then each planned one on
    SIGUSR2 (`VOXOS_VOICE_INJECT_LIST`), one result awaited at a time."""
    import os
    import signal

    from voxos_brain.config import Config
    from voxos_brain.ipc.attach import attached_app
    from voxos_brain.voice.service import VoiceService

    lst = home / "inject.txt"
    lst.write_text("\n".join([str(plan[0][2])] + [str(p) for _, _, p in plan]) + "\n", encoding="utf-8")
    rows: list[dict[str, Any]] = []
    if os.environ.get("VOXOS_SLOW_CALLBACKS"):  # report anything that blocks the brain's event loop > 50 ms
        import logging

        loop = asyncio.get_running_loop()
        loop.set_debug(True)
        loop.slow_callback_duration = 0.05
        logging.basicConfig(level=logging.WARNING)
    # With the face (`--face`): the key-up acknowledgement updates the real Pulse, as in daily use.
    env = {"VOXOS_VOICE_INJECT_LIST": str(lst), "VOXOS_PTT_HOTKEY": "off"}
    async with attached_app(env=env, args=("--face",)) as server:
        svc = VoiceService(server, Config(), home=home)
        try:
            await asyncio.sleep(6)  # the app's startup work (index, scripts) is done, as when it has been running
            pid = server.attached_pid
            assert pid is not None, "no app process"
            for i, item in enumerate([("warmup", "", plan[0][2]), *plan]):
                subprocess.run(["/usr/bin/open", "-b", "com.apple.finder"], check=False)
                await asyncio.sleep(1.0)
                # The service keeps its last 10 results: a new one is a different last object, not a longer list.
                last = svc.results[-1] if svc.results else None
                os.kill(pid, signal.SIGUSR2)
                t0 = time.monotonic()
                while time.monotonic() - t0 < 45 and (svc.results[-1] if svc.results else None) is last:
                    await asyncio.sleep(0.05)
                res = svc.results[-1] if svc.results and svc.results[-1] is not last else None
                u = svc.loop.history[-1] if svc.loop.history else None
                if i == 0:
                    continue
                row = {"id": item[0], "text": item[1], **_row(svc, res, u)}
                row["heard_right"] = heard_right(item[0], row["transcript"])
                row["audio_file_bytes"] = item[2].stat().st_size - 44
                rows.append(row)
                print(json.dumps({k: row[k] for k in ("id", "status", "route", "ack_ms", "stt_final_ms", "done_ms")}))
        finally:
            await svc.aclose()
    return rows


async def run(repeat: int, out_dir: Path, only: list[str] | None = None, cold: bool = False) -> dict[str, Any]:
    repo = Path(__file__).resolve().parents[3]
    wavs = await _speak(repo / "build" / "voice-latency")
    home = repo / "build" / "eval-home" / f"voice-latency-{datetime.now():%Y%m%d-%H%M%S}"
    home.mkdir(parents=True, exist_ok=True)
    rows = []
    chosen = [(pid, text, wavs[pid]) for pid, text, _ in PHRASES if not only or pid in only]
    if not cold:
        rows = await _warm([c for _ in range(repeat) for c in chosen], home)
    for r in range(repeat if cold else 0):
        for pid, text, _ in PHRASES:
            if only and pid not in only:
                continue
            subprocess.run(["/usr/bin/open", "-b", "com.apple.finder"], check=False)  # same start for each
            await asyncio.sleep(0.8)
            row = {"id": pid, "text": text, "run": r, **await _one(wavs[pid], home)}
            rows.append(row)
            print(json.dumps({k: row[k] for k in ("id", "status", "route", "ack_ms", "stt_final_ms", "done_ms")}))
    fast = [x for x in rows if x["route"] == "fast" and x["status"] == "done" and x.get("heard_right", True)]

    def col(k: str, rs: list[dict[str, Any]]) -> dict[str, Any]:
        v = [float(x[k]) for x in rs if x.get(k) is not None]
        return {"n": len(v), "p50": nearest(v, 0.5), "p95": nearest(v, 0.95), "max": round(max(v), 1) if v else None}

    summary = {
        "runs": len(rows),
        "misheard": [
            {
                "id": x["id"],
                "transcript": x["transcript"],
                "audio_bytes": x.get("audio_bytes"),
                "audio_file_bytes": x.get("audio_file_bytes"),
            }
            for x in rows
            if not x.get("heard_right", True)
        ],
        "done_fast": len(fast),
        "other": [
            {"id": x["id"], "status": x["status"], "route": x["route"], "transcript": x["transcript"]}
            for x in rows
            if x not in fast
        ],
        "ack_ms": col("ack_ms", rows),
        "connect_ms": col("connect_ms", rows),
        "stt_final_ms": col("stt_final_ms", rows),
        "done_ms_fast": col("done_ms", fast),
    }
    git = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True)
    report = {
        "meta": {"git": git.stdout.strip(), "dirty": bool(dirty.stdout.strip()), "repeat": repeat},
        "summary": summary,
        "rows": rows,
    }
    d = out_dir / f"{datetime.now():%Y%m%d-%H%M%S}-voice_latency"
    d.mkdir(parents=True, exist_ok=True)
    (d / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"dir": str(d), **summary}


def main(repeat: int, out_dir: Path, only: list[str] | None = None, cold: bool = False) -> int:
    result = asyncio.run(run(repeat, out_dir, only, cold))
    print(json.dumps({k: v for k, v in result.items() if k != "other"}, indent=1))
    if result["other"]:
        print("not done on the fast path:", json.dumps(result["other"], ensure_ascii=False))
    return 0
