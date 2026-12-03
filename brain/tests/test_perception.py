"""brain → app requests (BrainServer.request) and the perceive helper, against a fake app."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect

from voxos_brain.brain.perception import PerceptionFailed, perceive
from voxos_brain.ipc.codec import decode, encode
from voxos_brain.ipc.server import BrainServer, NoClientError

FIXTURE = Path(__file__).resolve().parents[2] / "shared" / "fixtures" / "ipc" / "perceive.result.json"
Reply = Callable[[dict[str, Any]], Awaitable[str | None]]


@pytest.fixture
async def server(voxos_home: Path) -> AsyncIterator[BrainServer]:
    voxos_home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), voxos_home / "ipc.json")
    await srv.start()
    yield srv
    await srv.stop()


async def fake_app(server: BrainServer, reply: Reply) -> tuple[ClientConnection, asyncio.Task[None]]:
    """Connects like the app and answers every message with `reply(envelope)` (None = stay silent)."""
    ws = await connect(
        f"ws://127.0.0.1:{server.port}/", additional_headers={"Authorization": f"Bearer {server._token}"}
    )

    async def loop() -> None:
        async for raw in ws:
            out = await reply(json.loads(raw))
            if out is not None:
                await ws.send(out)

    task = asyncio.create_task(loop())
    await server.wait_for_client(2)
    return ws, task


def result_payload() -> dict[str, Any]:
    return dict(json.loads(FIXTURE.read_text())["payload"])


async def test_request_without_app_raises(server: BrainServer) -> None:
    with pytest.raises(NoClientError):
        await server.request("perceive.request", {"scope": "window"})


async def test_perceive_round_trip_carries_ids(server: BrainServer) -> None:
    seen: list[dict[str, Any]] = []

    async def reply(env: dict[str, Any]) -> str:
        seen.append(env)
        return encode("perceive.result", result_payload(), reply_to=env["id"], task_id=env.get("task_id"))

    ws, task = await fake_app(server, reply)
    result = await perceive(
        server, goal="Save", bundle_id="com.voxos.bench", settle=True, task_id="t1", step_id="s1"
    )
    assert result.state_hash == "sha256:9f2c"
    assert result.candidates[1].identifier == "new_note"
    assert result.settle is not None and result.settle.outcome == "quiet"
    req = seen[0]
    assert req["type"] == "perceive.request" and req["task_id"] == "t1" and req["step_id"] == "s1"
    assert req["payload"] == {
        "scope": "window",
        "goal": "Save",
        "bundle_id": "com.voxos.bench",
        "settle": True,
        "include_text_bearing": False,
    }
    task.cancel()
    await ws.close()


async def test_error_reply_raises_perception_failed(server: BrainServer) -> None:
    async def reply(env: dict[str, Any]) -> str:
        return encode("error", {"code": "perceive.own_app", "message": "no"}, reply_to=env["id"])

    ws, task = await fake_app(server, reply)
    with pytest.raises(PerceptionFailed) as e:
        await perceive(server)
    assert e.value.code == "perceive.own_app"
    task.cancel()
    await ws.close()


async def test_unrelated_messages_still_reach_handlers(server: BrainServer) -> None:
    got: asyncio.Queue[str] = asyncio.Queue()

    async def on_interrupt(msg: Any, conn: Any) -> None:
        await got.put(msg.type)

    server.on("user.interrupt", on_interrupt)

    async def reply(env: dict[str, Any]) -> str:
        # Something unrelated first, then the real answer.
        await ws.send(encode("user.interrupt", {"reason": "esc"}))
        return encode("perceive.result", result_payload(), reply_to=env["id"])

    ws, task = await fake_app(server, reply)
    await perceive(server)
    assert await asyncio.wait_for(got.get(), 1) == "user.interrupt"
    task.cancel()
    await ws.close()


async def test_timeout_and_cleanup(server: BrainServer) -> None:
    async def silent(env: dict[str, Any]) -> None:
        return None

    ws, task = await fake_app(server, silent)
    with pytest.raises(TimeoutError):
        await server.request("perceive.request", {"scope": "window"}, timeout=0.1)
    assert server._pending == {}
    task.cancel()
    await ws.close()


async def test_app_disconnect_fails_pending_request(server: BrainServer) -> None:
    async def hang_up(env: dict[str, Any]) -> None:
        await ws.close()
        return None

    ws, task = await fake_app(server, hang_up)
    with pytest.raises(NoClientError):
        await server.request("perceive.request", {"scope": "window"}, timeout=3)
    task.cancel()


def test_fixture_is_a_valid_result() -> None:
    msg = decode(FIXTURE.read_text())
    assert msg.type == "perceive.result"
