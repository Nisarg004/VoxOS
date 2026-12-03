from __future__ import annotations

import json
import sqlite3
import stat
from pathlib import Path

import pytest

from voxos_brain.learning.decision_log import SCHEMA_VERSION, Decision, DecisionLog


def _decision(**kw: object) -> Decision:
    base: dict[str, object] = {
        "question_type": "select_candidate",
        "question": "Which element is 'Returns dashboard'?",
        "options": [{"id": "c1", "label": "Returns dashboard"}, {"id": "c2", "label": "Returns archive"}],
        "probabilities": {"c1": 0.93, "c2": 0.07},
        "provider": "laya",
        "chosen": "c1",
        "tier": "T2",
        "task_id": "t1",
        "step_id": "s4",
    }
    base.update(kw)
    return Decision(**base)  # type: ignore[arg-type]


def test_schema_created_versioned_and_private(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    log.close()
    db = sqlite3.connect(tmp_path / "voxos.db")
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    cols = {r[1] for r in db.execute("PRAGMA table_info(decisions)")}
    assert {
        "state_summary",
        "question",
        "options",
        "chosen",
        "probabilities",
        "provider",
        "tier",
        "outcome",
        "user_correction",
        "latency_ms",
    } <= cols
    assert stat.S_IMODE((tmp_path / "voxos.db").stat().st_mode) == 0o600


def test_record_outcome_correction_roundtrip(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    i = log.record(_decision(latency_ms=12.5))
    log.set_outcome(i, "fail")
    log.set_correction(i, "c2")
    (row,) = log.rows(task_id="t1")
    assert row["outcome"] == "fail" and row["user_correction"] == "c2"
    assert row["probabilities"] == {"c1": 0.93, "c2": 0.07} and row["latency_ms"] == 12.5


def test_text_fields_are_redacted(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    log.record(
        _decision(
            question="File for PAN ABCPS1234K",
            state_summary={"focused": "rahul@acme.in"},
            options=[{"id": "c1", "label": "Call 9876543210"}],
            probabilities={"c1": 1.0},
        )
    )
    (row,) = log.rows()
    blob = json.dumps(row)
    assert "ABCPS1234K" not in blob and "rahul@acme.in" not in blob and "9876543210" not in blob


def test_chosen_must_be_an_option(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    with pytest.raises(ValueError):
        log.record(_decision(chosen="c9"))


def test_unknown_id_raises(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    with pytest.raises(KeyError):
        log.set_outcome(42, "pass")


def test_export_jsonl_skips_shadow_by_default(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    log.record(_decision())
    log.record(_decision(shadow=True))
    out = tmp_path / "d.jsonl"
    assert log.export_jsonl(out) == 1
    assert log.export_jsonl(out, include_shadow=True) == 2
    assert json.loads(out.read_text().splitlines()[0])["chosen"] == "c1"


def test_reopen_keeps_rows(tmp_path: Path) -> None:
    DecisionLog(tmp_path / "voxos.db").record(_decision())
    assert len(list(DecisionLog(tmp_path / "voxos.db").rows())) == 1
