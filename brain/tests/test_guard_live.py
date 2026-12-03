"""Phase 1 gate, live (PRD §12): the kill switch stops within 100 ms, takeover pauses within 200 ms.

Runs the real app (`VoxOS --attach-brain`, a real NSApplication with the guard's event monitors) against
bench-native. Input is injected from a separate process at the HID level without the VoxOS tag, i.e.
exactly as the guard sees a person's input. The kill key is F19 (VOXOS_KILL_KEYCODE) so the injected key
can't disturb whatever app the user has in front; the code path is the same as Esc.

Latency = from the input event's timestamp to the moment the app finished stopping the action, measured by the
app and reported in act.result (the brain also receives user.interrupt).

Opt-in (or `make test-guard`):
    make app && evals/bench-native/build.sh && VOXOS_LIVE_AX=1 uv run pytest -q -s tests/test_guard_live.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection

from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, REPO, attached_app
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.schemas.generated.ipc.act_result import ActResult
from voxos_brain.schemas.generated.ipc.user_interrupt import UserInterrupt

BENCH_BINARY = REPO / "build" / "VoxBench.app" / "Contents" / "MacOS" / "VoxBench"
INJECT_SRC = REPO / "scripts" / "inject_input.swift"
PORT = 47855
F19 = 80
TRIALS = 5

pytestmark = pytest.mark.skipif(
    os.environ.get("VOXOS_LIVE_AX") != "1" or not DEFAULT_APP_BINARY.exists() or not BENCH_BINARY.exists(),
    reason="set VOXOS_LIVE_AX=1 and build VoxOS.app + VoxBench.app",
)


def bench(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/__bench/{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=3) as r:
        return dict(json.loads(r.read()))


@pytest.fixture(scope="module")
def bench_app() -> Iterator[None]:
    proc = subprocess.Popen([str(BENCH_BINARY), "--control-port", str(PORT)], stdout=subprocess.DEVNULL)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            bench("GET", "health")
            break
        except OSError:
            time.sleep(0.1)
    time.sleep(0.5)
    yield
    proc.terminate()
    proc.wait(5)


@pytest.fixture(scope="module")
def inject() -> Iterator[Path]:
    out = Path(tempfile.mkdtemp()) / "inject_input"
    subprocess.run(["swiftc", "-O", str(INJECT_SRC), "-o", str(out)], check=True)
    yield out


FP = {"fingerprint": {"identifier": "list_search"}}
BUNDLE = "com.voxos.bench"


class Session:
    def __init__(self, server: BrainServer) -> None:
        self.server = server
        self.interrupts: list[str] = []
        self.n = 0
        server.on("user.interrupt", self._on_interrupt)

    async def _on_interrupt(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, UserInterrupt)
        self.interrupts.append(msg.payload.reason.value)

    async def task(self, status: str) -> None:
        await self.server.broadcast(
            "task.update", {"title": "guard test", "status": status, "trace_id": "t", "steps": []}
        )
        await asyncio.sleep(0.05)

    async def act(self, action: dict[str, Any], timeout: float = 15) -> ActResult:
        self.n += 1
        aid = f"g{self.n}"
        await self.server.broadcast("act.preview", {"action_id": aid, "label": "guard test", "preview_ms": 0})
        await asyncio.sleep(0.02)
        reply = await self.server.request(
            "act.execute", {"action_id": aid, "action": action}, timeout=timeout
        )
        assert isinstance(reply.payload, ActResult), reply.payload
        return reply.payload


def hid_idle_s() -> float:
    out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True).stdout
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else 99.0


async def wait_idle(min_s: float = 1.5, max_s: float = 60) -> None:
    """Real input during a trial is a real takeover; start trials only when nobody is using the Mac."""
    t0 = time.monotonic()
    while hid_idle_s() < min_s and time.monotonic() - t0 < max_s:  # noqa: ASYNC110 (polling an OS counter)
        await asyncio.sleep(0.25)


def long_typing() -> dict[str, Any]:
    return {"type": "type_text", "target": FP, "value": "a" * 400, "bundle_id": BUNDLE}


async def stop_trial(s: Session, inject: Path, how: list[str], reason: str) -> float:
    for _ in range(3):
        latency = await _stop_trial(s, inject, how, reason)
        if latency is not None:
            return latency
    raise AssertionError("every attempt was pre-empted by real input")


async def _stop_trial(s: Session, inject: Path, how: list[str], reason: str) -> float | None:
    await wait_idle()
    bench("POST", "reset", {"variant": "A", "seed": 0, "screen": "list"})
    await asyncio.sleep(0.3)
    s.interrupts.clear()
    await s.task("running")  # arms the guard, clears any earlier pause
    running = asyncio.create_task(s.act(long_typing()))
    await asyncio.sleep(0.5)
    await asyncio.to_thread(subprocess.run, [str(inject), *how], check=True, capture_output=True)
    result = await running
    if result.error is not None and result.error.code.value == "paused":
        await s.task("cancelled")  # a real person touched the Mac before the trial started: try again
        return None
    assert not result.ok and result.error is not None and result.error.code.value == "cancelled", result
    m = re.search(r"stopped: (\w+) \(([\d.]+) ms after the input\)", result.error.message or "")
    assert m, result.error.message
    assert m.group(1) == reason
    await asyncio.sleep(0.1)
    assert reason in s.interrupts, f"brain got no user.interrupt ({s.interrupts})"
    typed = len(bench("GET", "state")["state"].get("list.query") or "")
    assert typed < 400, "typing continued after the stop"
    # Paused: nothing more runs until the brain says the task is running again.
    after = await s.act(
        {"type": "click", "target": {"fingerprint": {"identifier": "nav_form"}}, "bundle_id": BUNDLE}
    )
    assert after.error is not None and after.error.code.value == "paused"
    await s.task("cancelled")
    return float(m.group(2))


async def test_kill_switch_and_takeover_latency(
    bench_app: None, inject: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOXOS_KILL_KEYCODE", str(F19))
    async with attached_app() as server:
        s = Session(server)
        await asyncio.sleep(0.3)  # let the app's monitors start
        kill = [await stop_trial(s, inject, ["key", str(F19)], "esc") for _ in range(TRIALS)]
        takeover = [await stop_trial(s, inject, ["nudge", "6"], "takeover") for _ in range(TRIALS)]

        # Not armed (no task running): the user's input is just the user's input.
        await s.task("done")
        await wait_idle()
        s.interrupts.clear()
        await asyncio.to_thread(subprocess.run, [str(inject), "nudge", "6"], check=True, capture_output=True)
        await asyncio.sleep(0.3)
        assert s.interrupts == [], "takeover fired outside a run"

        # Our own (tagged) pointer input during a run is not a takeover.
        await wait_idle()
        await s.task("running")
        bench("POST", "reset", {"variant": "A", "seed": 0, "screen": "list"})
        await asyncio.sleep(0.3)
        r = await s.act(
            {
                "type": "double_click",
                "target": {"fingerprint": {"identifier": "nav_table"}},
                "bundle_id": BUNDLE,
            }
        )
        await asyncio.sleep(0.3)
        assert r.ok, r
        assert s.interrupts == [], f"our own click counted as a takeover: {s.interrupts}"
        await s.task("done")

    print(f"\n[S4] kill switch (ms, input → action stopped): {kill}")
    print(f"[S4] takeover (ms, input → run paused): {takeover}")
    assert max(kill) < 100, kill
    assert max(takeover) < 200, takeover
