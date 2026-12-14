"""Data controls and retention (PRD §8, ADR-0018).

`inventory()` says what VoxOS stores, where, how much and for how long (Settings > Privacy & data).
`apply_retention()` removes what is older than `[privacy]` allows (brain start + daily).
`delete_all()` is "Delete all local data": every store emptied, settings and keys kept.

Deleted rows must really be gone: SQLite keeps deleted content in free pages and in the WAL, so every delete
runs with `secure_delete`, then checkpoints the WAL and VACUUMs. Databases are emptied with DELETE, not
unlinked, so connections other code holds stay valid. Log files are rewritten in place (both writers append
with O_APPEND, so no writer is left pointing past the end).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from voxos_brain.config import Config
from voxos_brain.trust.audit import AuditLog

log = logging.getLogger("voxos.trust.data")

DAY_MS = 86_400_000
ACTIVE_TASKS = ("planning", "running", "paused", "waiting_user")
LOG_FILES = ("brain.jsonl", "voxos.jsonl")


@dataclass(frozen=True)
class StoreInfo:
    key: str
    label: str
    location: Path
    size_bytes: int
    items: int | None = None
    retention_days: int | None = None
    oldest_ms: int | None = None
    note: str | None = None


@dataclass(frozen=True)
class Paths:
    home: Path
    logs: Path

    @property
    def tasks(self) -> Path:
        return self.home / "tasks.db"

    @property
    def decisions(self) -> Path:
        return self.home / "voxos.db"

    @property
    def tiers(self) -> Path:
        return self.home / "tiers.db"

    @property
    def audit(self) -> Path:
        return self.home / "audit.db"

    @property
    def skills(self) -> Path:
        return self.home / "skills"

    @property
    def batches(self) -> Path:
        return self.home / "batches"

    @property
    def browser(self) -> Path:
        return self.home / "browser"

    @property
    def recordings(self) -> Path:
        return self.home / "recordings"

    @property
    def memory(self) -> Path:
        return self.home / "memory.db"

    @property
    def learning(self) -> Path:
        return self.home / "learning"


# ---------------------------------------------------------------------------------------------- sizes
def _db_size(path: Path) -> int:
    return sum(p.stat().st_size for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm")) if p.exists())


def _dir_size(path: Path) -> tuple[int, int]:
    size = files = 0
    if path.exists():
        for p in path.rglob("*"):
            try:
                if p.is_file() and not p.is_symlink():
                    size += p.stat().st_size
                    files += 1
            except OSError:
                continue
    return size, files


def _scalar(path: Path, sql: str) -> int | None:
    if not path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            v = con.execute(sql).fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return int(v) if v is not None else None


def inventory(paths: Paths, cfg: Config) -> list[StoreInfo]:
    pv = cfg.privacy
    out = [
        StoreInfo(
            "tasks",
            "Task history and checkpoints",
            paths.tasks,
            _db_size(paths.tasks),
            _scalar(paths.tasks, "SELECT COUNT(*) FROM tasks"),
            pv.tasks_days,
            _scalar(paths.tasks, "SELECT MIN(created_ms) FROM tasks"),
            "Unfinished tasks are kept until they finish, so they can resume.",
        ),
        StoreInfo(
            "decisions",
            "Decision log (redacted)",
            paths.decisions,
            _db_size(paths.decisions),
            _scalar(paths.decisions, "SELECT COUNT(*) FROM decisions"),
            pv.decisions_days,
            _scalar(paths.decisions, "SELECT MIN(ts_ms) FROM decisions"),
            "Used to calibrate VoxOS's decisions on this Mac.",
        ),
        StoreInfo(
            "audit",
            "Audit log (redacted, hash-chained)",
            paths.audit,
            _db_size(paths.audit),
            _scalar(paths.audit, "SELECT COUNT(*) FROM audit"),
            pv.audit_days,
            _scalar(paths.audit, "SELECT MIN(ts_ms) FROM audit"),
        ),
        StoreInfo(
            "tiers",
            "Per-app tier preferences",
            paths.tiers,
            _db_size(paths.tiers),
            _scalar(paths.tiers, "SELECT COUNT(*) FROM tier_outcomes"),
            None,
            None,
            "Which execution tier works in each app. Kept until deleted.",
        ),
        StoreInfo(
            "memory",
            "Memory (contacts, clients, learned phrases)",
            paths.memory,
            _db_size(paths.memory),
            _scalar(paths.memory, "SELECT COUNT(*) FROM entities"),
            None,
            _scalar(paths.memory, "SELECT MIN(created_ms) FROM entities"),
            "What your words mean, learned when you picked between names. Kept until you delete it.",
        ),
    ]
    for key, label, path, days, note in (
        ("skills", "Taught skills", paths.skills, None, "Kept until you delete them."),
        (
            "batches",
            "Batch checkpoints",
            paths.batches,
            pv.batches_days,
            "Output files you saved are not here.",
        ),
        ("recordings", "Run recordings", paths.recordings, pv.recordings_days, None),
        (
            "learning",
            "Calibration results",
            paths.learning,
            None,
            "Fitted from the decision log; contain no text, only numbers.",
        ),
        (
            "browser",
            "VoxOS Chrome profile",
            paths.browser,
            None,
            "Sign-ins and cookies of the VoxOS Chrome only (not your own Chrome).",
        ),
    ):
        size, files = _dir_size(path)
        out.append(StoreInfo(key, label, path, size, files, days, None, note))
    log_size = sum((paths.logs / f).stat().st_size for f in LOG_FILES if (paths.logs / f).exists())
    out.append(StoreInfo("logs", "Logs (redacted)", paths.logs, log_size, None, pv.logs_days))
    return out


# ---------------------------------------------------------------------------------------------- deleting
def _delete_rows(path: Path, sql: str, args: tuple[object, ...] = ()) -> int:
    """Delete rows for good: secure_delete overwrites them, the WAL is truncated, VACUUM rebuilds the file."""
    if not path.exists():
        return 0
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        con.execute("PRAGMA secure_delete=ON")
        n = con.execute(sql, args).rowcount
        if n:
            con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    return max(n, 0)


def _secure_vacuum(path: Path) -> None:
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()


def _prune_log(path: Path, cutoff_ms: int) -> int:
    """Drop JSON lines older than the cutoff, rewriting the file in place (writers use O_APPEND)."""
    if not path.exists():
        return 0
    with path.open("r+", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
        keep: list[str] = []
        for line in lines:
            try:
                ts = int(json.loads(line).get("ts", 0))
            except (ValueError, AttributeError, TypeError):
                ts = cutoff_ms  # unreadable lines go with their neighbours' age: keep
            if ts >= cutoff_ms:
                keep.append(line)
        removed = len(lines) - len(keep)
        if removed:
            f.seek(0)
            f.writelines(keep)
            f.truncate()
    return removed


def _remove_old_files(folder: Path, cutoff_ms: int) -> int:
    n = 0
    if not folder.exists():
        return 0
    for p in sorted(folder.rglob("*"), reverse=True):
        try:
            if p.is_file() and p.stat().st_mtime * 1000 < cutoff_ms:
                p.unlink()
                n += 1
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
        except OSError:
            continue
    return n


def apply_retention(paths: Paths, cfg: Config, *, now_ms: int | None = None) -> dict[str, int]:
    now = now_ms or int(time.time() * 1000)
    pv = cfg.privacy

    def cut(days: int) -> int:
        return now - days * DAY_MS

    out: dict[str, int] = {}
    marks = ",".join("?" * len(ACTIVE_TASKS))
    out["tasks"] = _delete_rows(
        paths.tasks,
        f"DELETE FROM tasks WHERE status NOT IN ({marks}) AND updated_ms < ?",  # noqa: S608 (placeholders only)
        (*ACTIVE_TASKS, cut(pv.tasks_days)),
    )
    out["decisions"] = _delete_rows(
        paths.decisions, "DELETE FROM decisions WHERE ts_ms < ?", (cut(pv.decisions_days),)
    )
    if paths.audit.exists():
        audit = AuditLog(paths.audit)
        try:
            out["audit"] = audit.prune(cut(pv.audit_days), now_ms=now)
        finally:
            audit.close()
        if out["audit"]:
            _secure_vacuum(paths.audit)
    out["batches"] = _remove_old_files(paths.batches, cut(pv.batches_days))
    out["recordings"] = _remove_old_files(paths.recordings, cut(pv.recordings_days))
    out["logs"] = sum(_prune_log(paths.logs / f, cut(pv.logs_days)) for f in LOG_FILES)
    removed = {k: v for k, v in out.items() if v}
    if removed:
        log.info("retention", extra={"removed": removed})
    return out


def delete_all(
    paths: Paths,
    *,
    quit_browser: Callable[[Path], object] | None = None,
) -> dict[str, int]:
    """'Delete all local data' (the app asked the user first). Keeps config.toml, app_policy.toml and keys.
    The audit chain continues from an anchor with one record saying the data was deleted."""
    out: dict[str, int] = {}
    out["tasks"] = _delete_rows(paths.tasks, "DELETE FROM tasks")
    out["decisions"] = _delete_rows(paths.decisions, "DELETE FROM decisions")
    out["tiers"] = _delete_rows(paths.tiers, "DELETE FROM tier_outcomes")
    out["memory"] = _delete_rows(paths.memory, "DELETE FROM entities")
    _delete_rows(paths.memory, "DELETE FROM phrases")
    audit = AuditLog(paths.audit)
    try:
        out["audit"] = audit.delete_all()
    finally:
        audit.close()
    _secure_vacuum(paths.audit)
    if quit_browser is not None and paths.browser.exists():
        try:
            quit_browser(paths.browser)
        except Exception:
            log.warning("could not quit the VoxOS Chrome before deleting its profile")
    for key, folder in (
        ("skills", paths.skills),
        ("batches", paths.batches),
        ("recordings", paths.recordings),
        ("learning", paths.learning),
        ("browser", paths.browser),
    ):
        _, files = _dir_size(folder)
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        out[key] = files
    n = 0
    for f in LOG_FILES:
        p = paths.logs / f
        if p.exists():
            with p.open("r+", encoding="utf-8") as fh:
                n += sum(1 for _ in fh)
                fh.seek(0)
                fh.truncate()
    out["logs"] = n
    log.info("all local data deleted", extra={"removed": out})
    return out


def secure_file(path: Path) -> None:
    """Logs and stores are private to the user (0600)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
