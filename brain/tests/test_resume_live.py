"""Phase 2 gate, live (PRD §12): a killed brain resumes the task from its checkpoint.

A real brain process (`python -m voxos_brain run`, with the real app attached and the real planner) works on
a four-step command on bench-native. When two steps are checkpointed as verified, the process is killed with
SIGKILL (no handler runs). A new brain process (`python -m voxos_brain resume <task>`) must finish the task
from the checkpoint: the bench's own record shows each field set exactly once and the form saved.

Opt-in: spends OpenRouter credit (one or two planner calls) and drives the bench.
    make app && evals/bench-native/build.sh
    VOXOS_LIVE_AGENT=1 uv run pytest -q -s tests/test_resume_live.py
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, REPO

pytestmark = pytest.mark.skipif(os.environ.get("VOXOS_LIVE_AGENT") != "1", reason="live agent test (opt-in)")

BENCH_BINARY = REPO / "build" / "VoxBench.app" / "Contents" / "MacOS" / "VoxBench"
BENCH = "http://127.0.0.1:47811/__bench"
COMMAND = "Fill the form with name Kiran Rao, email kiran@rao.example and category Firm, then save it"
TASK = f"t-kill-{int(time.time())}"
POLICY = ["--non-interactive", "--yes"]  # no prompts; approve the high-risk Save


def _bench(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{BENCH}/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        out: dict[str, Any] = json.loads(r.read())
        return out


@pytest.fixture
def bench() -> Iterator[None]:
    proc = None
    try:
        _bench("health")
    except OSError:
        assert BENCH_BINARY.exists(), "run evals/bench-native/build.sh first"
        proc = subprocess.Popen([str(BENCH_BINARY), "--control-port", "47811"], stdout=subprocess.DEVNULL)
        for _ in range(100):
            try:
                _bench("health")
                break
            except OSError:
                time.sleep(0.1)
    _bench("reset", {"variant": "A", "seed": 0, "screen": "form"})
    yield
    if proc:
        proc.terminate()


def _verified_steps(db: Path) -> tuple[str, int]:
    if not db.exists():
        return "", 0
    con = sqlite3.connect(db)
    try:
        row = con.execute("SELECT status, state FROM tasks WHERE task_id = ?", (TASK,)).fetchone()
    except sqlite3.OperationalError:
        return "", 0
    finally:
        con.close()
    if not row:
        return "", 0
    data = (json.loads(row[1]).get("checkpoint") or {}).get("data") or {}
    return row[0], int(data.get("verified_steps", 0))


def _brain(args: list[str], home: Path) -> subprocess.Popen[str]:
    assert DEFAULT_APP_BINARY.exists(), "run `make app` first"
    # The real `.env` at the repo root (the conftest hides it from every other test).
    env = {**os.environ, "VOXOS_HOME": str(home), "VOXOS_ENV_FILE": str(REPO / ".env")}
    return subprocess.Popen(
        [sys.executable, "-m", "voxos_brain", *args, "--bundle-id", "com.voxos.bench", *POLICY],
        env=env,
        stdout=subprocess.PIPE,
        stderr=(home / f"{args[0]}.stderr").open("w"),
        text=True,
    )


def test_killed_brain_resumes_from_checkpoint(bench: None, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    db = home / "tasks.db"
    first = _brain(["run", COMMAND, "--task-id", TASK], home)
    deadline = time.monotonic() + 120
    status, verified = "", 0
    while time.monotonic() < deadline and first.poll() is None:
        status, verified = _verified_steps(db)
        if verified >= 2:
            break
        time.sleep(0.05)
    assert first.poll() is None, (
        f"the first brain ended before the kill (status {status!r}): "
        + (home / "run.stderr").read_text()[-2000:]
    )
    assert verified >= 2, f"no checkpoint with 2 verified steps within 120 s ({status!r}, {verified})"
    os.kill(first.pid, signal.SIGKILL)
    first.wait(10)
    killed_at = verified
    events_at_kill = [e for e in _bench("state")["events"] if e.get("via") == "ui"]
    time.sleep(2)  # the attached app notices its brain is gone and exits

    second = _brain(["resume", TASK], home)
    out, _ = second.communicate(timeout=180)
    res = json.loads(out)
    snap = _bench("state")
    events = [e for e in snap["events"] if e.get("via") == "ui"]
    sets = [e["id"] for e in events if e["kind"] in ("set", "select")]
    print(
        json.dumps(
            {
                "killed_after_verified_steps": killed_at,
                "events_at_kill": [e["id"] for e in events_at_kill],
                "resume_status": res["status"],
                "resume_steps": res["steps"],
                "resume_planner_calls": res["planner_calls"],
                "events_total": [e["id"] for e in events],
            }
        )
    )
    assert res["status"] == "done" and res["resumed"], res["message"]
    assert snap["state"]["form.saved"]["name"] == "Kiran Rao"
    assert snap["state"]["form.saved"]["email"] == "kiran@rao.example"
    assert snap["state"]["form.saved"]["category"] == "Firm"
    # Nothing done before the kill was done again.
    assert sets.count("form_name") == 1 and sets.count("form_email") == 1, sets
