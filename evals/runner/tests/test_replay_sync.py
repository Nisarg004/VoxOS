"""The replay sync check's judgement (ADR-0019), with the movie decoding faked: what counts as in sync."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.recorder import sha256_file

from voxos_evals import replay_sync

T0 = 1_765_000_000_000
DISPLAY = {"x": 0, "y": 0, "w": 1512, "h": 982}


def recorded_run(
    home: Path, *, started: int = T0, ended: int = T0 + 8_000, step: tuple[int, int] = (2_000, 4_000)
) -> None:
    rec = home / "recordings"
    rec.mkdir(parents=True)
    movie = rec / "t-1.mov"
    movie.write_bytes(b"movie")
    side = {
        "run_id": "t-1",
        "state": "stopped",
        "path": str(movie),
        "started_ms": started,
        "ended_ms": ended,
        "frames": 80,
        "display_frame": DISPLAY,
        "gaps": [],
    }
    (rec / "t-1.json").write_text(json.dumps(side))
    audit = AuditLog(home / "audit.db")
    audit.append("command", {"text": "Fill name Neha Gupta"}, task_id="t-1")
    audit.append(
        "step",
        {"goal": "Type the name", "outcome": "verified", "started_ms": T0 + step[0]},
        task_id="t-1",
    )
    audit.append("recording", {"file": "t-1.mov", "sha256": sha256_file(movie)}, task_id="t-1")
    audit.close()


def bench(value: str, t_ms: int, epoch: int = T0 - 1_000) -> dict[str, Any]:
    return {
        "reset_epoch_ms": epoch,
        "events": [
            {"seq": 1, "t_ms": t_ms, "kind": "set", "id": "form_name", "value": value, "via": "ui"},
            {"seq": 2, "t_ms": t_ms + 10, "kind": "set", "id": "x", "value": "ab", "via": "ui"},  # too short
            {
                "seq": 3,
                "t_ms": t_ms + 20,
                "kind": "set",
                "id": "pw",
                "value": "<redacted>",
                "via": "ui",
                "secure": True,
            },
        ],
    }


def fake_frames(appears_at_offset: int, value: str, duration: int) -> Any:
    def fn(
        movie: Path, display: dict[str, float], offsets: list[int], crop: Any, app_binary: Any = None
    ) -> dict[str, Any]:
        out = []
        for o in offsets:
            actual = (o // 100) * 100  # a frame every 100 ms: the one at or before the offset
            texts = (
                [{"text": value, "confidence": 1.0, "frame": {"x": 0, "y": 0, "w": 1, "h": 1}}]
                if actual >= appears_at_offset
                else []
            )
            texts.append(
                {"text": f"Type '{value}' into Name", "confidence": 1.0, "frame": {"x": 0, "y": 0, "w": 1, "h": 1}}
            )
            out.append({"offset_ms": o, "actual_ms": actual, "texts": texts, "luma": 80})
        return {"duration_ms": duration, "frames": out}

    return fn


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # The audit's step record is stamped with the wall clock: keep the video around "now".
    import time

    global T0
    T0 = int(time.time() * 1000) - 4_000
    return tmp_path / "home"


def test_value_seen_right_after_the_bench_event_is_in_sync(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_run(home, started=T0, ended=T0 + 30_000)
    # Bench event at wall T0 + 3_000 (epoch T0 - 1_000, t_ms 4_000): video offset 3_000.
    monkeypatch.setattr(replay_sync, "frames", fake_frames(3_100, "Neha Gupta", 30_000))
    r = replay_sync.check(home, "t-1", bench("Neha Gupta", 4_000, epoch=T0 - 1_000), None)
    assert r["recorded"] and r["intact"] is True
    assert [p["result"] for p in r["probes"]] == ["in_sync"]
    assert r["probes"][0]["lag_ms"] == 100
    assert r["ok"] is True and r["duration_error_ms"] == 0
    assert r["steps"] == 1 and r["steps_outside_video"] == []


def test_a_value_shown_before_the_bench_had_it_is_out_of_sync(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_run(home, started=T0, ended=T0 + 30_000)
    monkeypatch.setattr(replay_sync, "frames", fake_frames(2_500, "Neha Gupta", 30_000))  # 500 ms early
    r = replay_sync.check(home, "t-1", bench("Neha Gupta", 4_000, epoch=T0 - 1_000), None)
    assert r["probes"][0]["result"] == "out_of_sync" and r["probes"][0]["lag_ms"] == -500
    assert r["ok"] is False


def test_a_value_already_on_screen_is_not_measured(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_run(home, started=T0, ended=T0 + 30_000)
    monkeypatch.setattr(replay_sync, "frames", fake_frames(0, "Neha Gupta", 30_000))
    r = replay_sync.check(home, "t-1", bench("Neha Gupta", 4_000, epoch=T0 - 1_000), None)
    assert r["probes"][0]["result"] == "already_on_screen"


def test_a_changed_file_or_wrong_duration_fails(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_run(home, started=T0, ended=T0 + 30_000)
    (home / "recordings" / "t-1.mov").write_bytes(b"edited")
    monkeypatch.setattr(replay_sync, "frames", fake_frames(3_100, "Neha Gupta", 29_000))
    r = replay_sync.check(home, "t-1", bench("Neha Gupta", 4_000, epoch=T0 - 1_000), None)
    assert r["intact"] is False and r["duration_error_ms"] == -1_000 and r["ok"] is False


def test_unrecorded_run_says_why(home: Path) -> None:
    home.mkdir(parents=True)
    audit = AuditLog(home / "audit.db")
    audit.append("recording_failed", {"error": "Screen Recording permission is needed"}, task_id="t-2")
    audit.close()
    r = replay_sync.check(home, "t-2", {"events": []}, None)
    assert r["recorded"] is False and "permission" in r["reason"]
