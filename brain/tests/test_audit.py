"""Audit log hash chain (PRD §8, Phase 7 gate: chain verification passes; tampering is detected)."""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from voxos_brain.trust.audit import AuditLog, chain_hash


@pytest.fixture
def audit(tmp_path: Path) -> Iterator[AuditLog]:
    log = AuditLog(tmp_path / "audit.db", actor="tester")
    for i in range(5):
        log.append("step", {"n": i, "goal": f"step {i}"}, task_id="t-1", actor="voice", ts_ms=1000 + i)
    yield log
    log.close()


def _raw(log: AuditLog) -> sqlite3.Connection:
    """A second connection that bypasses the class (the 'attacker'), with the triggers dropped."""
    con = sqlite3.connect(log.path, isolation_level=None)
    con.execute("DROP TRIGGER IF EXISTS audit_no_update")
    con.execute("DROP TRIGGER IF EXISTS audit_no_delete")
    return con


def test_fresh_chain_verifies(audit: AuditLog) -> None:
    v = audit.verify()
    assert v.ok, v.reason
    assert (v.records, v.head_seq, v.anchor_seq) == (5, 5, 0)
    recs = list(audit.records())
    assert recs[0].prev_hash == "0" * 64
    assert all(b.prev_hash == a.hash for a, b in itertools.pairwise(recs))
    assert recs[0].data["user"] == "tester" and recs[0].actor == "voice"


def test_empty_log_verifies(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "a.db")
    assert log.verify().ok
    log.close()


def test_data_is_redacted_before_hashing(audit: AuditLog) -> None:
    rec = audit.append("command", {"text": "mail rahul@acme.in and call 9876543210"}, task_id="t-2")
    assert rec.data["text"] == "mail [EMAIL] and call [PHONE]"
    stored = (
        sqlite3.connect(audit.path).execute("SELECT data FROM audit WHERE seq = ?", (rec.seq,)).fetchone()
    )
    assert "rahul" not in stored[0] and "9876543210" not in stored[0]
    assert audit.verify().ok


def test_update_and_delete_are_refused(audit: AuditLog) -> None:
    con = sqlite3.connect(audit.path, isolation_level=None)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("UPDATE audit SET kind = 'x' WHERE seq = 2")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("DELETE FROM audit WHERE seq = 2")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM anchor")


def test_changed_record_is_detected(audit: AuditLog) -> None:
    data = json.dumps({"goal": "step 2", "n": 2, "user": "tester", "extra": "x"}, sort_keys=True)
    _raw(audit).execute("UPDATE audit SET data = ? WHERE seq = 3", (data,))
    v = audit.verify()
    assert not v.ok and v.bad_seq == 3 and "changed" in (v.reason or "")


def test_deleted_record_is_detected(audit: AuditLog) -> None:
    _raw(audit).execute("DELETE FROM audit WHERE seq = 2")
    v = audit.verify()
    assert not v.ok and "missing" in (v.reason or "")


def test_reordered_records_are_detected(audit: AuditLog) -> None:
    con = _raw(audit)
    con.execute("UPDATE audit SET seq = 100 WHERE seq = 2")
    con.execute("UPDATE audit SET seq = 2 WHERE seq = 3")
    con.execute("UPDATE audit SET seq = 3 WHERE seq = 100")
    assert not audit.verify().ok


def test_inserted_record_with_recomputed_hash_breaks_the_next(audit: AuditLog) -> None:
    """A forged record in the middle (hash recomputed for itself) still breaks the record after it."""
    con = _raw(audit)
    recs = list(audit.records())
    for seq in range(5, 2, -1):
        con.execute("UPDATE audit SET seq = ? WHERE seq = ?", (seq + 1, seq))
    body = {"seq": 3, "ts_ms": 1, "task_id": "t-1", "kind": "confirm", "actor": "user", "data": {}}
    con.execute(
        "INSERT INTO audit VALUES (3, 1, 't-1', 'confirm', 'user', '{}', ?, ?)",
        (recs[1].hash, chain_hash(recs[1].hash, body)),
    )
    v = audit.verify()
    assert not v.ok and v.bad_seq == 4


def test_truncated_tail_is_detected_by_the_head(audit: AuditLog) -> None:
    _raw(audit).execute("DELETE FROM audit WHERE seq >= 4")
    v = audit.verify()
    assert not v.ok and "removed from the end" in (v.reason or "")


def test_missing_head_is_reported(audit: AuditLog) -> None:
    audit.head_path.unlink()
    assert not audit.verify().ok


def test_prune_keeps_the_chain_verifiable(audit: AuditLog) -> None:
    removed = audit.prune(older_than_ms=1003)  # records with ts 1000..1002
    assert removed == 3
    v = audit.verify()
    assert v.ok, v.reason
    assert v.anchor_seq == 3
    kinds = [r.kind for r in audit.records()]
    assert kinds == ["step", "step", "retention"]
    assert audit.prune(older_than_ms=0) == 0


def test_prune_never_removes_the_newest_record(audit: AuditLog) -> None:
    audit.prune(older_than_ms=10**15)
    assert audit.verify().ok
    assert [r.kind for r in audit.records()] == ["step", "retention"]


def test_delete_all_restarts_from_an_anchor(audit: AuditLog) -> None:
    assert audit.delete_all() == 5
    v = audit.verify()
    assert v.ok, v.reason
    recs = list(audit.records())
    assert [r.kind for r in recs] == ["data_deleted"] and recs[0].data["removed"] == 5
    audit.append("command", {"text": "hi"})
    assert audit.verify().ok


def test_two_processes_share_one_chain(tmp_path: Path) -> None:
    a = AuditLog(tmp_path / "audit.db")
    b = AuditLog(tmp_path / "audit.db")
    for i in range(10):
        (a if i % 2 else b).append("step", {"n": i})
    assert a.verify().ok and a.count() == 10
    a.close()
    b.close()


def test_file_modes(audit: AuditLog) -> None:
    assert audit.path.stat().st_mode & 0o777 == 0o600
    assert audit.head_path.stat().st_mode & 0o777 == 0o600
