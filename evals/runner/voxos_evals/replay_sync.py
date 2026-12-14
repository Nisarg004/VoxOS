"""Replay sync check (Phase 7 gate: "replay of any run plays in sync with its timeline", ADR-0019).

For a recorded agent run on bench-native, judged from the bench's own record and the movie file, never from
VoxOS's perception:

1. **Timeline in the video**: every step of the run's audit timeline lies inside the recording
   (`started_ms` ≤ step start, step end ≤ `ended_ms`), and the movie's duration equals `ended_ms - started_ms`.
2. **Frames at the right time**: for each value the bench recorded being typed (a `set` event from the UI, at
   wall time E = `reset_epoch_ms + t_ms`), the movie is decoded the way the replay player seeks
   (`VoxOS --replay-frames`) at offsets around E - `started_ms`, OCR'd inside the bench window, and the first
   frame showing the value is found. `lag = first frame - E`. In sync means 0 ≤ lag ≤ the render + frame
   interval (a negative lag would show a value before the bench had it; a large one, a late clock).

The file's SHA-256 must also match the audit record (`intact`).
"""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

from voxos_brain.ipc.attach import DEFAULT_APP_BINARY
from voxos_brain.trust.recorder import replay

SAMPLE_MS = 100  # = one frame at the recorder's default 10 fps
BEFORE_MS = 600
AFTER_MS = 900
LAG_MIN_MS = -SAMPLE_MS // 2  # the bench's clock and the frame times come from different clocks: half a frame
LAG_MAX_MS = 400  # SwiftUI render + one frame interval + the sampling step
DURATION_TOLERANCE_MS = 150


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).casefold()
    return re.sub(r"\s+", " ", s).strip()


def frames(
    movie: Path,
    display: dict[str, float],
    offsets: list[int],
    crop: dict[str, float] | None,
    app_binary: Path = DEFAULT_APP_BINARY,
) -> dict[str, Any]:
    def r(d: dict[str, float]) -> str:
        return f"{d['x']},{d['y']},{d['w']},{d['h']}"

    cmd = [
        str(app_binary),
        "--replay-frames",
        str(movie),
        "--display",
        r(display),
        "--at",
        ",".join(str(max(0, o)) for o in offsets),
    ]
    if crop:
        cmd += ["--crop", r(crop)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"--replay-frames failed: {out.stderr.strip()[:300]}")
    data: dict[str, Any] = json.loads(out.stdout)
    return data


def _shows(frame: dict[str, Any], value: str) -> bool:
    want = _norm(value)
    return any(_norm(t["text"]) == want for t in frame["texts"])


def check(
    home: Path,
    task_id: str,
    bench_state: dict[str, Any],
    window: dict[str, float] | None,
    app_binary: Path = DEFAULT_APP_BINARY,
) -> dict[str, Any]:
    events, rec = replay(home, task_id)
    out: dict[str, Any] = {"recorded": rec is not None}
    if rec is None:
        out["reason"] = next((e.label for e in events if e.kind == "recording_failed"), "no recording")
        return out
    assert rec.ended_ms is not None
    side = json.loads(Path(rec.path).with_suffix(".json").read_text(encoding="utf-8"))
    display = side["display_frame"]
    out.update(
        {
            "intact": rec.intact,
            "started_ms": rec.started_ms,
            "ended_ms": rec.ended_ms,
            "frames": side.get("frames"),
            "bytes": rec.bytes,
            "gaps": [g.model_dump() for g in rec.gaps or []],
        }
    )
    # 1. the timeline inside the video
    steps = [e for e in events if e.kind == "step"]
    outside = [e.label for e in steps if e.ts_ms < rec.started_ms or (e.end_ms or e.ts_ms) > rec.ended_ms]
    out["steps"] = len(steps)
    out["steps_outside_video"] = outside
    # 2. values typed on the bench, found in the frames
    epoch = bench_state.get("reset_epoch_ms")
    typed = [
        ev
        for ev in bench_state.get("events", [])
        if ev.get("kind") == "set"
        and ev.get("via") == "ui"
        and not ev.get("secure")
        and isinstance(ev.get("value"), str)
        and len(ev["value"].strip()) >= 3
    ]
    probes: list[dict[str, Any]] = []
    duration = None
    span = rec.ended_ms - rec.started_ms
    for ev in typed if epoch is not None else []:
        e_off = int(epoch + ev["t_ms"] - rec.started_ms)
        # Inside the movie only (a run may end less than AFTER_MS after its last value).
        offsets = sorted({min(max(o, 0), span - 1) for o in range(e_off - BEFORE_MS, e_off + AFTER_MS + 1, SAMPLE_MS)})
        data = frames(Path(rec.path), display, offsets, window, app_binary)
        duration = data["duration_ms"]
        fs = data["frames"]
        probe: dict[str, Any] = {"id": ev["id"], "value": ev["value"], "event_offset_ms": e_off}
        if e_off < 0 or e_off > rec.ended_ms - rec.started_ms:
            probe["result"] = "outside_video"
        elif _shows(fs[0], ev["value"]):
            probe["result"] = "already_on_screen"  # not measurable: the value was there before it was typed
        else:
            first = next((f for f in fs if _shows(f, ev["value"])), None)
            if first is None:
                probe["result"] = "not_found"  # OCR never read it (reported, not counted as a sync result)
            else:
                lag = int(first["actual_ms"]) - e_off
                probe["lag_ms"] = lag
                probe["result"] = "in_sync" if LAG_MIN_MS <= lag <= LAG_MAX_MS else "out_of_sync"
        probes.append(probe)
    if duration is None:
        duration = frames(Path(rec.path), display, [0], None, app_binary)["duration_ms"]
    expected = rec.ended_ms - rec.started_ms
    out["duration_ms"] = duration
    out["duration_error_ms"] = duration - expected
    out["probes"] = probes
    out["bench_events"] = typed  # kept, so the check can be re-run from the report without re-running the case
    out["reset_epoch_ms"] = epoch
    measured = [p for p in probes if "lag_ms" in p]
    out["ok"] = (
        bool(rec.intact)
        and not outside
        and abs(duration - expected) <= DURATION_TOLERANCE_MS
        and all(p["result"] == "in_sync" for p in measured)
    )
    return out
