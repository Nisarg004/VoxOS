"""Minimal IPC client: used by tests, the eval runner and `python -m voxos_brain ping`."""

from __future__ import annotations

import asyncio
import json
import secrets
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from websockets.asyncio.client import ClientConnection, connect

from voxos_brain.ipc.codec import Message, decode, encode

READY_PREFIX = "VOXOS_BRAIN_READY "


class BrainClient:
    def __init__(self, port: int, token: str) -> None:
        self.port = port
        self.token = token
        self._ws: ClientConnection | None = None
        self._pending: dict[str, asyncio.Future[Message]] = {}
        self._reader: asyncio.Task[None] | None = None
        self.inbox: asyncio.Queue[Message] = asyncio.Queue()
        self._seq = 0

    async def __aenter__(self) -> Self:
        self._ws = await connect(
            f"ws://127.0.0.1:{self.port}/", additional_headers={"Authorization": f"Bearer {self.token}"}
        )
        self._reader = asyncio.create_task(self._read())
        return self

    async def __aexit__(self, *exc: object | TracebackType | None) -> None:
        if self._reader:
            self._reader.cancel()
        if self._ws:
            await self._ws.close()

    async def _read(self) -> None:
        assert self._ws is not None
        async for raw in self._ws:
            msg = decode(raw)
            fut = self._pending.pop(msg.envelope.reply_to or "", None)
            if fut is not None and not fut.done():
                fut.set_result(msg)
            else:
                await self.inbox.put(msg)

    async def send_raw(self, raw: str) -> None:
        assert self._ws is not None
        await self._ws.send(raw)

    async def request(self, type_: str, payload: dict[str, Any], timeout: float = 5.0) -> Message:
        raw = encode(type_, payload)
        msg_id = json.loads(raw)["id"]
        fut: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        await self.send_raw(raw)
        return await asyncio.wait_for(fut, timeout)

    async def ping(self) -> float:
        """Round-trip time in milliseconds."""
        self._seq += 1
        t0 = time.perf_counter()
        reply = await self.request("health.ping", {"seq": self._seq})
        rtt = (time.perf_counter() - t0) * 1000
        if reply.type != "health.pong" or getattr(reply.payload, "seq", None) != self._seq:
            raise RuntimeError(f"unexpected reply {reply.type}")
        return rtt


@dataclass
class LaunchedBrain:
    proc: asyncio.subprocess.Process
    port: int
    token: str

    async def stop(self) -> int:
        if self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.close()
        try:
            return await asyncio.wait_for(self.proc.wait(), 5)
        except TimeoutError:
            self.proc.terminate()
            return await self.proc.wait()


async def launch_brain(env: dict[str, str] | None = None, timeout: float = 20.0) -> LaunchedBrain:
    """Launch `python -m voxos_brain serve` exactly as the app does (docs/IPC.md)."""
    token = secrets.token_hex(32)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "voxos_brain",
        "serve",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=env,
    )
    assert proc.stdin and proc.stdout
    proc.stdin.write(f"{token}\n".encode())
    await proc.stdin.drain()
    line = await asyncio.wait_for(proc.stdout.readline(), timeout)
    text = line.decode().strip()
    if not text.startswith(READY_PREFIX):
        proc.kill()
        raise RuntimeError(f"brain did not become ready: {text!r}")
    info = json.loads(text[len(READY_PREFIX) :])
    return LaunchedBrain(proc, int(info["port"]), token)


def read_ipc_file(path: Path) -> tuple[int, str]:
    data = json.loads(path.read_text())
    return int(data["port"]), str(data["token"])


def summarize(rtts: list[float]) -> dict[str, float | int]:
    s = sorted(rtts)
    return {
        "n": len(s),
        "p50_ms": round(statistics.median(s), 3),
        "p95_ms": round(s[max(0, int(len(s) * 0.95) - 1)], 3),
        "max_ms": round(s[-1], 3),
    }
