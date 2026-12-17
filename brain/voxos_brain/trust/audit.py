"""Audit log (PRD §8, ADR-0018): append-only SQLite with a hash chain.

Who, command, plan, each step (tier, decision, confidence, action, verification result, latency),
confirmations, handoffs, provider used and mode: one record per event, written as it happens (a crash loses
nothing already done). Every record's data is PII-redacted before it is written.

Integrity:
- Each record stores `prev_hash` and `hash = sha256(prev_hash + "\\n" + canonical JSON of the record)`.
  Changing, inserting, re-ordering or deleting a record breaks the chain at that record.
- SQLite triggers refuse UPDATE and DELETE on the records. Only retention (`prune`) and "Delete all local
  data" (`delete_all`) remove records, oldest first, inside one transaction that moves the **anchor** (the
  seq and hash of the last removed record) and then appends a record saying what was removed. Verification
  starts from the anchor, so the chain stays checkable after pruning.
- The head (last seq + hash) is also written to `audit.head` next to the database, so cutting records off
  the end is detected too.

Limitation (ADR-0018): this detects accidental damage and naive edits. Someone with write access to the
support directory can rebuild the whole chain; the head is not signed or held outside the Mac.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from voxos_brain.trust.redaction import redact

SCHEMA_VERSION = 1
GENESIS = "0" * 64

_DDL = """
CREATE TABLE IF NOT EXISTS audit (
    seq       INTEGER PRIMARY KEY,
    ts_ms     INTEGER NOT NULL,
    task_id   TEXT,
    kind      TEXT NOT NULL,
    actor     TEXT NOT NULL,
    data      TEXT NOT NULL,      -- canonical JSON, redacted
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_task ON audit(task_id, seq);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts_ms);
CREATE TABLE IF NOT EXISTS anchor (
    id     INTEGER PRIMARY KEY CHECK (id = 1),
    seq    INTEGER NOT NULL,
    hash   TEXT NOT NULL,
    ts_ms  INTEGER NOT NULL,
    reason TEXT NOT NULL
);
"""
_NO_UPDATE = (
    "CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit "
    "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END"
)
_NO_DELETE = (
    "CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit "
    "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END"
)
_NO_ANCHOR_DELETE = (
    "CREATE TRIGGER IF NOT EXISTS anchor_no_delete BEFORE DELETE ON anchor "
    "BEGIN SELECT RAISE(ABORT, 'audit anchor cannot be deleted'); END"
)


# Values VoxOS makes itself: random hex, not personal data. Some contain digits that look like a phone or
# account number (about 1 in 18 digests); redacting them broke the link between a run, its recording and the
# digest, so an untouched recording looked tampered with. Only these keys,
# and only when the whole value has the shape.
_OWN_IDS = {
    "sha256": re.compile(r"[0-9a-f]{64}"),
    "run_id": re.compile(r"[bt]-[0-9a-f]{12}"),
    "file": re.compile(r"[bt]-[0-9a-f]{12}(-r[0-9]+)?\.mov"),
}


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def chain_hash(prev_hash: str, record: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + "\n" + canonical(record)).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuditRecord:
    seq: int
    ts_ms: int
    task_id: str | None
    kind: str
    actor: str
    data: dict[str, Any]
    prev_hash: str
    hash: str

    def body(self) -> dict[str, Any]:
        """What the hash covers (everything but the hashes themselves)."""
        return {
            "seq": self.seq,
            "ts_ms": self.ts_ms,
            "task_id": self.task_id,
            "kind": self.kind,
            "actor": self.actor,
            "data": self.data,
        }


@dataclass(frozen=True)
class Verification:
    ok: bool
    records: int
    head_seq: int
    head_hash: str
    anchor_seq: int
    bad_seq: int | None = None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "records": self.records,
            "head_seq": self.head_seq,
            "head_hash": self.head_hash,
            "anchor_seq": self.anchor_seq,
            "bad_seq": self.bad_seq,
            "reason": self.reason,
        }


class AuditLog:
    """One instance per process; appends are serialised across processes by SQLite's write lock."""

    def __init__(self, path: Path, *, actor: str | None = None) -> None:
        self.path = path
        self.head_path = path.with_suffix(".head")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.user = actor or _os_user()
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"audit.db schema v{version} is newer than this brain (v{SCHEMA_VERSION})")
        if version < 1:
            self._db.executescript(_DDL)
            self._db.execute(
                "INSERT OR IGNORE INTO anchor (id, seq, hash, ts_ms, reason) VALUES (1, 0, ?, 0, 'genesis')",
                (GENESIS,),
            )
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        for trigger in (_NO_UPDATE, _NO_DELETE, _NO_ANCHOR_DELETE):
            self._db.execute(trigger)
        path.chmod(0o600)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ writing
    def append(
        self,
        kind: str,
        data: dict[str, Any] | None = None,
        *,
        task_id: str | None = None,
        actor: str | None = None,
        ts_ms: int | None = None,
    ) -> AuditRecord:
        """Append one redacted record and extend the chain. `actor` says who acted: the user (voice, typed,
        cli), VoxOS itself, or a skill/batch run; the OS user is recorded in every record's data."""
        payload = redact(dict(data or {}))
        for key, shape in _OWN_IDS.items():
            value = (data or {}).get(key)
            if isinstance(value, str) and shape.fullmatch(value):
                payload[key] = value
        payload.setdefault("user", self.user)
        payload = json.loads(canonical(payload))  # what is stored is exactly what is hashed
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                rec = self._append_locked(kind, payload, task_id, actor or "voxos", ts_ms or _now_ms())
                self._write_head(rec.seq, rec.hash)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return rec

    def _append_locked(
        self, kind: str, payload: dict[str, Any], task_id: str | None, actor: str, ts_ms: int
    ) -> AuditRecord:
        row = self._db.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            row = self._db.execute("SELECT seq, hash FROM anchor WHERE id = 1").fetchone()
        prev_seq, prev_hash = int(row[0]), str(row[1])
        rec = AuditRecord(prev_seq + 1, ts_ms, task_id, kind, actor, payload, prev_hash, "")
        rec = AuditRecord(**{**rec.__dict__, "hash": chain_hash(prev_hash, rec.body())})
        self._db.execute(
            "INSERT INTO audit (seq, ts_ms, task_id, kind, actor, data, prev_hash, hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (rec.seq, rec.ts_ms, rec.task_id, rec.kind, rec.actor, canonical(payload), prev_hash, rec.hash),
        )
        return rec

    def _write_head(self, seq: int, digest: str) -> None:
        tmp = self.head_path.with_suffix(".head.tmp")
        tmp.write_text(canonical({"seq": seq, "hash": digest}) + "\n", "utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, self.head_path)

    def _remove_through(self, last_seq: int, reason: str) -> int:
        """Remove records up to `last_seq` (inclusive) and move the anchor; the caller holds the lock and an
        open transaction. Returns how many were removed."""
        row = self._db.execute("SELECT seq, hash FROM audit WHERE seq = ?", (last_seq,)).fetchone()
        if row is None:
            return 0
        n = self._db.execute("SELECT COUNT(*) FROM audit WHERE seq <= ?", (last_seq,)).fetchone()[0]
        self._db.execute("DROP TRIGGER audit_no_delete")
        self._db.execute("DELETE FROM audit WHERE seq <= ?", (last_seq,))
        self._db.execute(_NO_DELETE)
        self._db.execute(
            "INSERT OR REPLACE INTO anchor (id, seq, hash, ts_ms, reason) VALUES (1, ?, ?, ?, ?)",
            (int(row[0]), str(row[1]), _now_ms(), reason),
        )
        return int(n)

    def prune(self, older_than_ms: int, *, now_ms: int | None = None) -> int:
        """Retention: remove records older than the cutoff (oldest first). Appends a `retention` record."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT MAX(seq) FROM audit WHERE ts_ms < ?", (older_than_ms,)
                ).fetchone()
                # Never prune the newest record: the chain's head must stay in the table.
                newest = self._db.execute("SELECT MAX(seq) FROM audit").fetchone()[0]
                last = row[0]
                if last is not None and newest is not None and last >= newest:
                    last = newest - 1
                removed = self._remove_through(int(last), "retention") if last else 0
                if removed:
                    rec = self._append_locked(
                        "retention",
                        json.loads(
                            canonical({"removed": removed, "before_ms": older_than_ms, "user": self.user})
                        ),
                        None,
                        "voxos",
                        now_ms or _now_ms(),
                    )
                    self._write_head(rec.seq, rec.hash)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return removed

    def delete_all(self) -> int:
        """'Delete all local data': every record goes; the chain continues from an anchor, and the first new
        record says the log was cleared (and by whom)."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                newest = self._db.execute("SELECT MAX(seq) FROM audit").fetchone()[0]
                removed = self._remove_through(int(newest), "deleted by the user") if newest else 0
                rec = self._append_locked(
                    "data_deleted",
                    json.loads(canonical({"removed": removed, "user": self.user})),
                    None,
                    "user",
                    _now_ms(),
                )
                self._write_head(rec.seq, rec.hash)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return removed

    # ------------------------------------------------------------------ reading
    def records(self, *, task_id: str | None = None, since_seq: int = 0) -> Iterator[AuditRecord]:
        sql = "SELECT seq, ts_ms, task_id, kind, actor, data, prev_hash, hash FROM audit WHERE seq > ?"
        args: list[Any] = [since_seq]
        if task_id is not None:
            sql += " AND task_id = ?"
            args.append(task_id)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY seq", args).fetchall()
        for r in rows:
            yield AuditRecord(int(r[0]), int(r[1]), r[2], r[3], r[4], json.loads(r[5]), r[6], r[7])

    def count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM audit").fetchone()[0])

    def oldest_ms(self) -> int | None:
        with self._lock:
            v = self._db.execute("SELECT MIN(ts_ms) FROM audit").fetchone()[0]
        return int(v) if v is not None else None

    def verify(self) -> Verification:
        """Walk the chain from the anchor: contiguous seqs, each prev_hash = the previous hash, each hash
        recomputed from the stored record, and the last record matching `audit.head`."""
        with self._lock:
            anchor = self._db.execute("SELECT seq, hash FROM anchor WHERE id = 1").fetchone()
            rows = self._db.execute(
                "SELECT seq, ts_ms, task_id, kind, actor, data, prev_hash, hash FROM audit ORDER BY seq"
            ).fetchall()
        anchor_seq, prev = int(anchor[0]), str(anchor[1])
        expected = anchor_seq + 1
        n = 0

        def bad(seq: int | None, reason: str) -> Verification:
            return Verification(False, n, expected - 1, prev, anchor_seq, seq, reason)

        for r in rows:
            seq = int(r[0])
            if seq != expected:
                return bad(seq, f"record {expected} is missing (next is {seq})")
            if r[6] != prev:
                return bad(seq, f"record {seq} does not follow the previous record (prev_hash differs)")
            try:
                data = json.loads(r[5])
            except json.JSONDecodeError:
                return bad(seq, f"record {seq} is not valid JSON")
            body = {
                "seq": seq,
                "ts_ms": int(r[1]),
                "task_id": r[2],
                "kind": r[3],
                "actor": r[4],
                "data": data,
            }
            digest = chain_hash(prev, body)
            if digest != r[7]:
                return bad(seq, f"record {seq} was changed after it was written (hash differs)")
            prev, expected, n = digest, seq + 1, n + 1
        head = self._read_head()
        last_seq = expected - 1
        if head is not None:
            if head["seq"] > last_seq:
                return Verification(
                    False, n, last_seq, prev, anchor_seq, last_seq + 1,
                    f"records {last_seq + 1}..{head['seq']} were removed from the end",
                )  # fmt: skip
            if head["seq"] == last_seq and head["hash"] != prev:
                return Verification(
                    False,
                    n,
                    last_seq,
                    prev,
                    anchor_seq,
                    last_seq,
                    "the last record does not match audit.head",
                )
        elif n:
            return Verification(False, n, last_seq, prev, anchor_seq, None, "audit.head is missing")
        return Verification(True, n, last_seq, prev, anchor_seq)

    def _read_head(self) -> dict[str, Any] | None:
        try:
            head = json.loads(self.head_path.read_text("utf-8"))
            return {"seq": int(head["seq"]), "hash": str(head["hash"])}
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None


def _os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def _now_ms() -> int:
    return int(time.time() * 1000)
