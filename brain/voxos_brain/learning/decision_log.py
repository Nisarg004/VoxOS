"""Decision log (PRD §9.1): the fuel for calibration and fine-tuning.

One row per decision: state summary, question, options, chosen, probabilities, provider, tier, outcome
(postcondition pass/fail), user correction, latency. Text fields are PII-redacted before they are written.
Local SQLite only; export to JSONL for training.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from voxos_brain.trust.redaction import redact

SCHEMA_VERSION = 2
Outcome = Literal["pending", "pass", "fail", "aborted"]
QuestionType = Literal["router", "choice", "score", "noul", "risk", "done", "select_candidate", "other"]

_DDL = """
CREATE TABLE IF NOT EXISTS decisions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_ms           INTEGER NOT NULL,
    run_id          TEXT,
    task_id         TEXT,
    step_id         TEXT,
    trace_id        TEXT,
    question_type   TEXT NOT NULL,
    question        TEXT NOT NULL,
    state_summary   TEXT NOT NULL,          -- JSON, redacted
    options         TEXT NOT NULL,          -- JSON list of {id, label, ...}, redacted
    chosen          TEXT,                   -- option id
    probabilities   TEXT NOT NULL,          -- JSON {option_id: p}
    provider        TEXT NOT NULL,          -- e.g. laya, ollama-selector, anthropic, rule
    tier            TEXT,                   -- T0..T4
    outcome         TEXT NOT NULL DEFAULT 'pending',
    user_correction TEXT,                   -- option id the user picked instead, if any
    latency_ms      REAL,
    shadow          INTEGER NOT NULL DEFAULT 0, -- 1 = shadow-mode decision, never executed
    executed        TEXT,                   -- v2: option id actually acted on (the outcome is about this one)
    source          TEXT NOT NULL DEFAULT 'live'  -- v2: live (real tasks) or bench (scripted eval labels)
);
CREATE INDEX IF NOT EXISTS decisions_task ON decisions(task_id, step_id);
CREATE INDEX IF NOT EXISTS decisions_ts ON decisions(ts_ms);
"""


@dataclass
class Decision:
    question_type: QuestionType
    question: str
    options: Sequence[dict[str, Any]]
    probabilities: dict[str, float]
    provider: str
    chosen: str | None = None
    state_summary: dict[str, Any] = field(default_factory=dict)
    tier: str | None = None
    run_id: str | None = None
    task_id: str | None = None
    step_id: str | None = None
    trace_id: str | None = None
    latency_ms: float | None = None
    shadow: bool = False
    source: Literal["live", "bench"] = "live"


class DecisionLog:
    """Thread-safe append-mostly log. Use one instance per process."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._migrate()
        path.chmod(0o600)

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"decision log schema v{version} is newer than this brain (v{SCHEMA_VERSION})")
        if version < 1:
            self._db.executescript(_DDL)
        elif version < 2:
            # v2 (S17): which option was executed, and where the row came from. Older rows keep NULL: their
            # outcome describes the executed step, but which option that was is unknown (ADR-0020).
            self._db.execute("ALTER TABLE decisions ADD COLUMN executed TEXT")
            self._db.execute("ALTER TABLE decisions ADD COLUMN source TEXT NOT NULL DEFAULT 'live'")
        self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def record(self, d: Decision) -> int:
        if d.chosen is not None and d.chosen not in {str(o.get("id")) for o in d.options}:
            raise ValueError(f"chosen {d.chosen!r} is not one of the options")
        row = (
            time.time_ns() // 1_000_000,
            d.run_id,
            d.task_id,
            d.step_id,
            d.trace_id,
            d.question_type,
            redact(d.question),
            json.dumps(redact(d.state_summary), ensure_ascii=False),
            json.dumps(redact(list(d.options)), ensure_ascii=False),
            d.chosen,
            json.dumps(d.probabilities),
            d.provider,
            d.tier,
            d.latency_ms,
            int(d.shadow),
            d.source,
        )
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO decisions (ts_ms, run_id, task_id, step_id, trace_id, question_type, question,"
                " state_summary, options, chosen, probabilities, provider, tier, latency_ms, shadow, source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                row,
            )
            return int(cur.lastrowid or 0)

    def set_outcome(self, decision_id: int, outcome: Outcome, *, executed: str | None = None) -> None:
        """The step's verified result, and which option was acted on (the planner's, or the user's pick)."""
        with self._lock:
            n = self._db.execute(
                "UPDATE decisions SET outcome=?, executed=COALESCE(?, executed) WHERE id=?",
                (outcome, executed, decision_id),
            ).rowcount
        if n != 1:
            raise KeyError(decision_id)

    def set_correction(self, decision_id: int, option_id: str) -> None:
        with self._lock:
            n = self._db.execute(
                "UPDATE decisions SET user_correction=? WHERE id=?", (option_id, decision_id)
            ).rowcount
        if n != 1:
            raise KeyError(decision_id)

    def rows(self, task_id: str | None = None) -> Iterator[dict[str, Any]]:
        sql, args = "SELECT * FROM decisions", cast(tuple[str, ...], ())
        if task_id is not None:
            sql, args = sql + " WHERE task_id=?", (task_id,)
        with self._lock:
            fetched = self._db.execute(sql + " ORDER BY id", args).fetchall()
        for r in fetched:
            out = dict(r)
            for k in ("state_summary", "options", "probabilities"):
                out[k] = json.loads(out[k])
            out["shadow"] = bool(out["shadow"])
            yield out

    def export_jsonl(self, path: Path, *, include_shadow: bool = False) -> int:
        n = 0
        with path.open("w", encoding="utf-8") as f:
            for r in self.rows():
                if r["shadow"] and not include_shadow:
                    continue
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
        return n
