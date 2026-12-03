"""Live end to end: brain → perceive.request → VoxOS.app (attach mode) → bench-native AX → perceive.result.

Opt-in (opens the bench window, needs the Accessibility permission for the process running the app):
    make app && evals/bench-native/build.sh && VOXOS_LIVE_AX=1 uv run pytest -q tests/test_perceive_live.py -s
`make test-perception` runs it together with the Swift live tests.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from voxos_brain.brain.perception import PerceptionFailed, perceive
from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, REPO, attached_app

BENCH_BINARY = REPO / "build" / "VoxBench.app" / "Contents" / "MacOS" / "VoxBench"
PORT = 47833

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
def bench_app() -> Iterator[subprocess.Popen[bytes]]:
    proc = subprocess.Popen([str(BENCH_BINARY), "--control-port", str(PORT)], stdout=subprocess.DEVNULL)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            bench("GET", "health")
            break
        except OSError:
            time.sleep(0.1)
    time.sleep(0.5)
    yield proc
    proc.terminate()
    proc.wait(5)


async def reset(screen: str = "form", variant: str = "A") -> None:
    bench("POST", "reset", {"variant": variant, "seed": 0, "screen": screen})
    await asyncio.sleep(0.3)


async def test_perceive_end_to_end(bench_app: subprocess.Popen[bytes]) -> None:
    bundle = "com.voxos.bench"
    async with attached_app() as server:
        await reset()
        r = await perceive(server, goal="click Save", bundle_id=bundle)
        assert r.app.bundle_id == bundle and r.app.pid == bench_app.pid
        assert r.candidates[0].identifier == "form_save", [c.identifier for c in r.candidates]
        assert r.secure_fields_present and r.tree_empty is False and len(r.candidates) <= 15

        # Secrets never cross IPC.
        bench("POST", "oracle", {"action": "set", "id": "form_password", "value": "hunter2-secret"})
        r = await perceive(server, goal="password", bundle_id=bundle)
        pw = next(c for c in r.candidates if c.identifier == "form_password")
        assert pw.value is None and pw.value_redacted is True
        assert "hunter2" not in r.model_dump_json()

        # Same state → same hash; a value change → a new hash.
        h1 = (await perceive(server, goal="Save", bundle_id=bundle)).state_hash
        h2 = (await perceive(server, goal="Save", bundle_id=bundle)).state_hash
        assert h1 == h2
        bench("POST", "oracle", {"action": "set", "id": "form_name", "value": "Asha"})
        await asyncio.sleep(0.2)
        assert (await perceive(server, goal="Save", bundle_id=bundle)).state_hash != h1

        # Settle after a navigation.
        bench("POST", "oracle", {"action": "navigate", "screen": "table"})
        r = await perceive(server, goal="sort by amount", bundle_id=bundle, settle=True)
        assert r.settle is not None and r.settle.outcome in ("quiet", "timeout") and r.settle.waited_ms >= 150
        assert "table_sort_amount" in [c.identifier for c in r.candidates]

        # Own app and missing app are refused with protocol error codes.
        with pytest.raises(PerceptionFailed) as e:
            await perceive(server, bundle_id="com.voxos.app")
        assert e.value.code == "perceive.own_app"
        with pytest.raises(PerceptionFailed) as e:
            await perceive(server, bundle_id="com.example.not-running")
        assert e.value.code == "perceive.app_not_running"

        # Round-trip latency over IPC (brain request → app walk → reply).
        await reset("table")
        rtts = []
        for _ in range(30):
            t0 = time.perf_counter()
            await perceive(server, goal="amount", bundle_id=bundle)
            rtts.append((time.perf_counter() - t0) * 1000)
        rtts.sort()
        p50, p95 = statistics.median(rtts), rtts[int(len(rtts) * 0.95) - 1]
        print(f"\n[S3] perceive over IPC (table, 30 runs): p50={p50:.1f} p95={p95:.1f} max={rtts[-1]:.1f} ms")
        assert p95 < 1000
