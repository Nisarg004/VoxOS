from __future__ import annotations

import asyncio
import json
import os
import secrets
import signal
import stat
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from voxos_brain.ipc.client import BrainClient, launch_brain, summarize
from voxos_brain.ipc.server import BrainServer


@pytest.fixture
async def server(voxos_home: Path) -> AsyncIterator[BrainServer]:
    voxos_home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), voxos_home / "ipc.json")
    await srv.start()
    yield srv
    await srv.stop()


def test_token_must_be_256_bit_hex(voxos_home: Path) -> None:
    with pytest.raises(ValueError):
        BrainServer("short", voxos_home / "ipc.json")


async def test_ipc_file_is_0600_and_removed_on_stop(server: BrainServer, voxos_home: Path) -> None:
    f = voxos_home / "ipc.json"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    data = json.loads(f.read_text())
    assert data["port"] == server.port and data["pid"] == os.getpid() and data["protocol"] == 1
    await server.stop()
    assert not f.exists()


@pytest.mark.parametrize("header", [None, "Bearer " + "0" * 64, "Basic abc"])
async def test_auth_rejected(server: BrainServer, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    with pytest.raises(InvalidStatus) as e:
        async with connect(f"ws://127.0.0.1:{server.port}/", additional_headers=headers):
            pass
    assert e.value.response.status_code == 401


async def test_ping_pong_latency(server: BrainServer) -> None:
    async with BrainClient(server.port, server._token) as c:
        for _ in range(10):
            await c.ping()
        stats = summarize([await c.ping() for _ in range(200)])
    assert stats["p95_ms"] < 10, stats


async def test_bad_message_gets_error_and_connection_survives(server: BrainServer) -> None:
    async with BrainClient(server.port, server._token) as c:
        await c.send_raw('{"id": "m1", "type": "foo.bar", "ts": 1, "payload": {}}')
        err = await asyncio.wait_for(c.inbox.get(), 5)
        assert err.type == "error" and err.envelope.reply_to == "m1"
        assert err.payload.code == "unknown_type"  # type: ignore[attr-defined]
        assert await c.ping() > 0


async def test_secrets_held_in_memory_and_never_logged(
    server: BrainServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    async with BrainClient(server.port, server._token) as c:
        await c.send_raw(
            __import__("voxos_brain.ipc.codec", fromlist=["encode"]).encode(
                "secrets.provide", {"secrets": {"anthropic_api_key": "sk-super-secret-value"}}
            )
        )
        await c.ping()  # ordering: the secret message was processed before the pong
    assert server.secret("anthropic_api_key") == "sk-super-secret-value"
    assert "sk-super-secret-value" not in caplog.text


async def test_launched_brain_exits_on_stdin_eof(voxos_home: Path) -> None:
    brain = await launch_brain(env={**os.environ})
    assert (voxos_home / "ipc.json").exists()
    async with BrainClient(brain.port, brain.token) as c:
        assert await c.ping() < 1000
    assert await brain.stop() == 0
    assert not (voxos_home / "ipc.json").exists()


async def test_launched_brain_exits_on_sigterm(voxos_home: Path) -> None:
    brain = await launch_brain(env={**os.environ})
    brain.proc.send_signal(signal.SIGTERM)
    assert await asyncio.wait_for(brain.proc.wait(), 5) == 0
    assert not (voxos_home / "ipc.json").exists()


async def test_brain_rejects_missing_token(voxos_home: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "voxos_brain",
        "serve",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ},
    )
    _, err = await asyncio.wait_for(proc.communicate(b""), 10)
    assert proc.returncode != 0 and b"token" in err


async def test_brain_creates_decision_log_on_start(voxos_home: Path) -> None:
    brain = await launch_brain(env={**os.environ})
    try:
        assert (voxos_home / "voxos.db").exists()
    finally:
        await brain.stop()


async def test_request_goes_to_the_most_recent_connection(server: BrainServer) -> None:
    """With two apps connected (a reconnect overlapping a stale socket, or the face-only recorder), a
    brain → app request goes to the newest connection; a set used to pick an arbitrary one."""
    from voxos_brain.ipc.codec import encode

    hdr = {"Authorization": f"Bearer {server._token}"}
    async with connect(f"ws://127.0.0.1:{server.port}/", additional_headers=hdr):
        for _ in range(50):
            if len(server.connections) == 1:
                break
            await asyncio.sleep(0.01)
        async with connect(f"ws://127.0.0.1:{server.port}/", additional_headers=hdr) as new:
            for _ in range(50):
                if len(server.connections) == 2:
                    break
                await asyncio.sleep(0.01)

            async def answer() -> None:
                env = json.loads(await new.recv())
                await new.send(
                    encode("health.pong", {"seq": 1, "version": "x", "uptime_s": 0}, reply_to=env["id"])
                )

            for _ in range(5):
                t = asyncio.create_task(answer())
                reply = await server.request("health.ping", {"seq": 1}, timeout=2)
                await t
                assert reply.type == "health.pong"
