"""Task state + checkpoints (PRD §5.3): one row per task in `tasks.db` (support dir, 0600).

The `TaskState` (shared/schemas/task_state.json) is saved after every verified step and at every status
change, so a task resumes after a crash, a brain restart or a handoff. Writes are atomic (one SQLite
transaction); the brain may be killed at any point and the last committed checkpoint is what resumes.

The state is stored verbatim (the plan's values are needed to resume exactly), in a 0600 file in the 0700
support directory. It is operational state, not a log: logs and cloud prompts stay redacted (PRD §8).
Retention and "delete all local data" arrive with the trust work (Phase 7).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from voxos_brain.schemas import TaskState

SCHEMA_VERSION = 1
ACTIVE = ("planning", "running", "paused", "waiting_user")
_ACTIVE_SQL = (
    "SELECT task_id, status, updated_ms FROM tasks WHERE status IN (?, ?, ?, ?) ORDER BY updated_ms DESC"
)
_DDL = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id     TEXT PRIMARY KEY,
    status      TEXT NOT NULL,
    goal        TEXT NOT NULL,
    state       TEXT NOT NULL,      -- TaskState JSON
    message     TEXT,
    created_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status, updated_ms);
"""


class TaskStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"tasks.db schema v{version} is newer than this brain (v{SCHEMA_VERSION})")
        if version < 1:
            self._db.executescript(_DDL)
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        path.chmod(0o600)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def save(self, state: TaskState, status: str, message: str | None = None) -> None:
        now = int(time.time() * 1000)
        body = state.model_dump_json(exclude_none=True)
        with self._lock:
            self._db.execute(
                "INSERT INTO tasks(task_id, status, goal, state, message, created_ms, updated_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(task_id) DO UPDATE SET "
                "status=excluded.status, goal=excluded.goal, state=excluded.state, "
                "message=excluded.message, updated_ms=excluded.updated_ms",
                (state.task_id, status, state.goal, body, message, now, now),
            )

    def load(self, task_id: str) -> tuple[TaskState, str, str | None] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT state, status, message FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        return TaskState.model_validate_json(row[0]), row[1], row[2]

    def active(self) -> Iterator[tuple[str, str, int]]:
        """(task_id, status, updated_ms) of unfinished tasks, newest first."""
        with self._lock:
            rows = self._db.execute(_ACTIVE_SQL, ACTIVE).fetchall()
        yield from ((r[0], r[1], r[2]) for r in rows)
