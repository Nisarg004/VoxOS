"""Phase 4 flows on the real bench (opt-in: VOXOS_LIVE_BENCH_FLOWS=1; spends OpenRouter credit, drives
the screen).

Everything real except the user: the real brain (`VoiceService` with the real planner, Laya and second
opinion; a typed command, as `command.text` would start it), the real VoxOS app with its eyes, hands, guard
and whole face (`--attach-brain --face --face-record`), and bench-native as the target. The user is played
by `VOXOS_FACE_SCRIPT` (answers through the face, the cards' own code path) and, for the password handoff,
by the bench's oracle (as the user typing). Each flow is screen-recorded (`screencapture -v`) when
VOXOS_RECORD_DIR is set. Hands off the Mac while it runs: real input is a takeover.

    make app && make bench-native && make flows-bench
Output: $VOXOS_FLOWS_OUT/<flow>/{journal.jsonl, frames/} and $VOXOS_RECORD_DIR/<flow>.mov.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.config import Config, Timeouts
from voxos_brain.ipc.attach import REPO, attached_app
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.task import TaskResult
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.voice.service import VoiceService

pytestmark = pytest.mark.skipif(
    os.environ.get("VOXOS_LIVE_BENCH_FLOWS") != "1", reason="live bench flows (opt-in; spends credit)"
)

BENCH = "http://127.0.0.1:47811/__bench"
BUNDLE = "com.voxos.bench"
END = {TaskStatus.done, TaskStatus.failed, TaskStatus.cancelled}


def _bench(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{BENCH}/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        out: dict[str, Any] = json.loads(r.read())
        return out


@pytest.fixture(autouse=True)
def _real_keys_and_bench(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXOS_ENV_FILE", str(REPO / ".env"))
    try:
        _bench("health")
    except OSError:
        pytest.skip("start bench-native first (make bench-native)")


def _out(name: str) -> Path:
    base = Path(os.environ.get("VOXOS_FLOWS_OUT") or tempfile.mkdtemp(prefix="voxos-bench-flows-"))
    out = base / name
    shutil.rmtree(out, ignore_errors=True)
    return out


class Recorder:
    """`screencapture -v` for the length of one flow (stopped with SIGINT, which makes it save the file)."""

    def __init__(self, name: str) -> None:
        d = os.environ.get("VOXOS_RECORD_DIR")
        self.path = (REPO / d / f"{name}.mov") if d else None
        self.proc: asyncio.subprocess.Process | None = None

    async def __aenter__(self) -> Recorder:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.unlink(missing_ok=True)
            self.proc = await asyncio.create_subprocess_exec(
                "/usr/sbin/screencapture", "-x", "-v", str(self.path),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
            await asyncio.sleep(1.0)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self.proc is not None and self.proc.returncode is None:
            await asyncio.sleep(1.0)
            with contextlib.suppress(ProcessLookupError):  # it stops by itself when the screen locks
                self.proc.send_signal(signal.SIGINT)
            try:
                await asyncio.wait_for(self.proc.wait(), 20)
            except TimeoutError:
                self.proc.kill()


async def run_flow(
    name: str,
    text: str,
    *,
    screen: str,
    script: list[dict[str, Any]] | None = None,
    cfg: Config | None = None,
    on_handoff: Any = None,
    timeout: float = 150,
) -> tuple[TaskResult, dict[str, Any], list[dict[str, Any]]]:
    _bench("reset", {"variant": "A", "seed": 0, "screen": screen})
    out = _out(name)
    home = Path(tempfile.mkdtemp(prefix="voxos-bench-flow-"))
    env = {"VOXOS_PTT_HOTKEY": "off", "VOXOS_MIC": "off", "VOXOS_FACE_SCRIPT": json.dumps(script or [])}
    cfg = cfg or Config(timeouts=Timeouts(preview_ms=400))
    async with Recorder(name), attached_app(env=env, args=["--face", "--face-record", str(out)]) as server:
        svc = VoiceService(server, cfg, bundle_id=BUNDLE, home=home)
        if on_handoff is not None:
            _hook(server, "handoff.request", on_handoff)
        try:
            await asyncio.sleep(1.5)  # the face settles (Pulse idle) before the command
            assert await svc._start(text, spoken=False)
            t0 = time.monotonic()
            res: TaskResult | None = None
            while time.monotonic() - t0 < timeout:
                ended = [r for r in svc.results if r.status in END]
                if ended:
                    res = ended[-1]
                    break
                await asyncio.sleep(0.25)
            await asyncio.sleep(3.0)  # the done flash and summary card stay on screen in the recording
        finally:
            await svc.aclose()
    shutil.rmtree(home, ignore_errors=True)
    state = _bench("state")["state"]
    journal = [json.loads(x) for x in (out / "journal.jsonl").read_text().splitlines() if x.strip()]
    assert res is not None, f"{name}: no end in {timeout}s; journal tail {journal[-3:]}"
    print(
        json.dumps({"flow": name, "status": res.status.value, "message": res.message, "cost": res.cost_usd})
    )
    return res, state, journal


def _hook(server: BrainServer, type_: str, fn: Any) -> None:
    orig = server.broadcast

    async def broadcast(t: str, payload: Any, **kw: Any) -> None:
        await orig(t, payload, **kw)
        if t == type_:
            await asyncio.to_thread(fn, payload)

    server.broadcast = broadcast  # type: ignore[method-assign,assignment]


def pulses(j: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for e in j:
        if not out or out[-1] != e["pulse"]:
            out.append(e["pulse"])
    return out


async def test_b_everyday_command() -> None:
    res, state, j = await run_flow("B_everyday", "Category ko Company kar do", screen="form")
    assert res.status == TaskStatus.done and state["form.category"] == "Company"
    p = pulses(j)
    assert {"planning", "acting", "done"} <= set(p)


async def test_c_risky_confirmed() -> None:
    script = [{"on": "confirm", "do": "confirm", "delay_ms": 2500}]
    res, state, j = await run_flow(
        "C_risky_confirm", "Delete this client using the actions menu", screen="menus", script=script
    )
    assert any(e.get("prompt", "").startswith("confirm:") for e in j)
    assert res.status == TaskStatus.done and state["menus.last"] is not None


async def test_c_risky_declined() -> None:
    script = [{"on": "confirm", "do": "cancel", "delay_ms": 2500}]
    res, state, j = await run_flow(
        "C_risky_decline", "Delete this client using the actions menu", screen="menus", script=script
    )
    assert any(e.get("prompt", "").startswith("confirm:") for e in j)
    assert res.status != TaskStatus.done and state["menus.last"] is None


async def test_d_handoff_user_types_password() -> None:
    def user_types(_payload: Any) -> None:
        time.sleep(1.0)
        _bench("oracle", {"action": "set", "id": "form_password", "value": "user-typed"})

    script = [
        {"on": "handoff", "do": "handoff_done", "delay_ms": 3500},
        {"on": "confirm", "do": "confirm", "delay_ms": 2500},
    ]
    res, state, j = await run_flow(
        "D_handoff",
        "Fill name Asha Rao, then let me type the password, then save the form",
        screen="form",
        script=script,
        on_handoff=user_types,
    )
    assert any(e.get("prompt", "").startswith("handoff:") for e in j)
    saved = state.get("form.saved") or {}
    assert (
        res.status == TaskStatus.done
        and saved.get("name") == "Asha Rao"
        and saved.get("password_set") is True
    )


async def test_h_pause_then_resume() -> None:
    script = [
        {"on": "acting", "do": "pause", "once": True, "delay_ms": 200},
        {"on": "paused", "do": "resume", "once": True, "delay_ms": 3000},
    ]
    res, state, j = await run_flow(
        "H_pause_resume",
        "Fill name Neha Gupta, email neha@gupta.example and category Firm in the form",
        screen="form",
        script=script,
    )
    assert "paused" in [e.get("run_status") for e in j]
    assert res.status == TaskStatus.done
    assert state["form.name"] == "Neha Gupta" and state["form.category"] == "Firm"


async def test_i_cloud_unreachable() -> None:
    cfg = Config(timeouts=Timeouts(preview_ms=400))
    cfg.openrouter.base_url = "http://127.0.0.1:9/api/v1"  # nothing listens: the planner is unreachable
    res, state, j = await run_flow(
        "I_cloud_down", "Category ko Company kar do", screen="form", cfg=cfg, timeout=90
    )
    assert res.status == TaskStatus.failed and res.outcome == "cloud_failed"
    assert state["form.category"] != "Company"
    assert any(e.get("degraded") for e in j)
