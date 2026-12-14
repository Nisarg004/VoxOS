"""Data controls and retention (PRD §8, ADR-0018): inventory, retention, 'Delete all local data'."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from voxos_brain.config import Config, Privacy, logs_dir
from voxos_brain.console import ConsoleService
from voxos_brain.ipc.codec import decode, encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.learning.decision_log import Decision, DecisionLog
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.memory.tiers import TierMemory
from voxos_brain.schemas.generated.ipc.privacy_delete import PrivacyDelete
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.data import DAY_MS, Paths, apply_retention, delete_all, inventory

NOW = 1_800_000_000_000
OLD = NOW - 400 * DAY_MS
SECRET = "Ravi-Unique-Marker-7731"


def _task(con: sqlite3.Connection, task_id: str, status: str, ts: int) -> None:
    con.execute(
        "INSERT INTO tasks (task_id, status, goal, state, message, created_ms, updated_ms) "
        "VALUES (?,?,?,?,?,?,?)",
        (task_id, status, f"goal {SECRET}", "{}", None, ts, ts),
    )


@pytest.fixture
def stores(voxos_home: Path) -> Paths:
    paths = Paths(voxos_home, logs_dir())
    TaskStore(paths.tasks).close()
    con = sqlite3.connect(paths.tasks, isolation_level=None)
    _task(con, "t-old-done", "done", OLD)
    _task(con, "t-old-paused", "paused", OLD)  # unfinished: kept, it can still resume
    _task(con, "t-new", "done", NOW)
    con.close()
    dl = DecisionLog(paths.decisions)
    for ts in (OLD, NOW):
        did = dl.record(Decision("choice", f"which {SECRET}?", [{"id": "a"}], {"a": 1.0}, "rule"))
        dl._db.execute("UPDATE decisions SET ts_ms = ? WHERE id = ?", (ts, did))
    dl.close()
    tm = TierMemory(paths.tiers)
    tm.record("com.x", [{"tier": "T2", "ok": True}])
    tm.close()
    audit = AuditLog(paths.audit)
    audit.append("command", {"text": SECRET}, task_id="t-old-done", ts_ms=OLD)
    audit.append("command", {"text": "new"}, task_id="t-new", ts_ms=NOW)
    audit.close()
    (paths.skills / "add_client").mkdir(parents=True)
    (paths.skills / "add_client" / "v1.json").write_text("{}")
    paths.batches.mkdir()
    old_batch = paths.batches / "b-old.json"
    old_batch.write_text("{}")
    import os

    os.utime(old_batch, (OLD / 1000, OLD / 1000))
    (paths.batches / "b-new.json").write_text("{}")
    os.utime(paths.batches / "b-new.json", (NOW / 1000, NOW / 1000))
    paths.browser.mkdir()
    (paths.browser / "Cookies").write_text("x")
    (paths.logs / "brain.jsonl").write_text(
        json.dumps({"ts": OLD, "msg": SECRET}) + "\n" + json.dumps({"ts": NOW, "msg": "new"}) + "\n"
    )
    (paths.logs / "voxos.jsonl").write_text(json.dumps({"ts": OLD, "event": "old"}) + "\n")
    (voxos_home / "config.toml").write_text("mode = 'hybrid'\n")
    (voxos_home / "app_policy.toml").write_text('["com.x"]\narchive = "high"\n')
    return paths


def test_inventory_lists_every_store(stores: Paths) -> None:
    inv = {i.key: i for i in inventory(stores, Config())}
    assert set(inv) == {
        "tasks",
        "decisions",
        "audit",
        "tiers",
        "skills",
        "batches",
        "recordings",
        "browser",
        "logs",
        "memory",
        "learning",
    }
    assert inv["tasks"].items == 3 and inv["tasks"].retention_days == 30
    assert inv["decisions"].items == 2 and inv["audit"].items == 2
    assert inv["skills"].items == 1 and inv["skills"].retention_days is None
    assert inv["recordings"].retention_days == 14  # PRD §8 default
    assert all(i.size_bytes >= 0 for i in inv.values())


def test_retention_removes_only_what_is_old(stores: Paths) -> None:
    removed = apply_retention(stores, Config(privacy=Privacy(audit_days=30)), now_ms=NOW)
    assert removed["tasks"] == 1 and removed["decisions"] == 1 and removed["audit"] == 1
    assert removed["batches"] == 1 and removed["logs"] == 2
    con = sqlite3.connect(stores.tasks)
    assert {r[0] for r in con.execute("SELECT task_id FROM tasks")} == {"t-old-paused", "t-new"}
    con.close()
    audit = AuditLog(stores.audit)
    assert audit.verify().ok  # the chain stays verifiable after pruning
    assert [r.kind for r in audit.records()] == ["command", "retention"]
    audit.close()
    assert (stores.batches / "b-new.json").exists() and not (stores.batches / "b-old.json").exists()
    assert SECRET not in (stores.logs / "brain.jsonl").read_text()
    assert "new" in (stores.logs / "brain.jsonl").read_text()
    # A second pass has nothing left to do.
    assert not any(apply_retention(stores, Config(privacy=Privacy(audit_days=30)), now_ms=NOW).values())


def test_deleted_rows_are_gone_from_the_file(stores: Paths) -> None:
    """secure_delete + VACUUM + WAL truncation: the old decision's text is not left in free pages."""
    apply_retention(stores, Config(), now_ms=NOW)
    raw = b"".join(p.read_bytes() for p in stores.home.glob("voxos.db*"))
    assert raw.count(SECRET.encode()) == 1  # only the recent decision's row remains


def test_delete_all(stores: Paths) -> None:
    quit_called: list[Path] = []
    out = delete_all(stores, quit_browser=quit_called.append)
    assert out["tasks"] == 3 and out["decisions"] == 2 and out["tiers"] == 1 and out["audit"] == 2
    assert out["skills"] == 1 and out["browser"] == 1 and out["logs"] == 3
    for db in (stores.tasks, stores.decisions, stores.audit):
        raw = b"".join(p.read_bytes() for p in db.parent.glob(db.name + "*"))
        assert SECRET.encode() not in raw, db
    assert not stores.skills.exists() and not stores.browser.exists() and not stores.batches.exists()
    assert (stores.logs / "brain.jsonl").read_text() == ""
    assert quit_called == [stores.browser]
    audit = AuditLog(stores.audit)
    assert audit.verify().ok and [r.kind for r in audit.records()] == ["data_deleted"]
    audit.close()
    # Settings are kept.
    assert (stores.home / "config.toml").exists() and (stores.home / "app_policy.toml").exists()
    # The stores still work afterwards.
    ts = TaskStore(stores.tasks)
    assert list(ts.active()) == []
    ts.close()


class _Conn:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))


async def test_console_privacy_query_and_busy_refusal(stores: Paths, tmp_path: Path) -> None:
    server = BrainServer("a" * 64, tmp_path / "ipc.json", mode="hybrid")
    busy = True
    svc = ConsoleService(server, Config(), home=stores.home, logs=stores.logs, busy=lambda: busy)
    res = svc.privacy(verify=True)
    assert res.audit.verified and res.audit.ok and res.audit.records == 2
    assert any(
        r.bundle_id == "com.x" and r.verb == "archive" and r.risk.value == "high" for r in res.app_policy
    )
    assert any(r.bundle_id == "com.apple.mail" for r in res.app_policy)  # defaults merged
    assert {s.key for s in res.stores} >= {"tasks", "audit", "browser"}
    assert res.policy_file and res.policy_file.endswith("app_policy.toml")

    msg = decode(encode("privacy.delete", PrivacyDelete(confirm="delete all local data")))
    conn = _Conn()
    await svc._on_privacy_delete(msg, conn)  # type: ignore[arg-type]
    reply = conn.sent[-1]["payload"]
    assert isinstance(reply, dict) and "task is running" in str(reply["error"]) and not reply.get("deleted")
    assert (stores.skills / "add_client" / "v1.json").exists(), "nothing was deleted while busy"

    busy = False
    svc.busy = lambda: busy
    await svc._on_privacy_delete(msg, conn)  # type: ignore[arg-type]
    reply = conn.sent[-1]["payload"]
    assert isinstance(reply, dict) and reply["deleted"]["skills"] == 1 and reply["audit"]["ok"] is True
    assert not stores.skills.exists()


def test_delete_needs_the_exact_phrase() -> None:
    with pytest.raises(ValueError):
        PrivacyDelete(confirm="yes")
