"""WebSocket IPC server (brain side). Protocol: docs/IPC.md."""

from __future__ import annotations

import asyncio
import hmac
import http
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from voxos_brain import __version__
from voxos_brain.ipc.codec import CodecError, Message, decode, encode
from voxos_brain.schemas.generated.ipc.health_ping import HealthPing
from voxos_brain.schemas.generated.ipc.health_pong import HealthPong
from voxos_brain.schemas.generated.ipc.secrets_provide import SecretsProvide
from voxos_brain.telemetry.tracing import tracer

log = logging.getLogger("voxos.ipc")

Handler = Callable[[Message, ServerConnection], Awaitable[None]]
PROTOCOL_VERSION = 1


def write_ipc_file(path: Path, port: int, token: str) -> None:
    """Atomically write ipc.json with mode 0600 (never readable by other users)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(
            {
                "protocol": PROTOCOL_VERSION,
                "port": port,
                "token": token,
                "pid": os.getpid(),
                "version": __version__,
            },
            f,
        )
    tmp.replace(path)


class BrainServer:
    def __init__(self, token: str, ipc_file: Path, mode: str = "hybrid") -> None:
        if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
            raise ValueError("token must be 64 lowercase hex characters (256 bits)")
        self._token = token
        self._ipc_file = ipc_file
        self._mode = mode
        self._server: Server | None = None
        self._started = time.monotonic()
        self._handlers: dict[str, Handler] = {}
        self.connections: set[ServerConnection] = set()
        self._port: int | None = None
        # Secrets from the Keychain, held in memory only (PRD §8). Never logged.
        self._secrets: dict[str, str] = {}
        self.on("health.ping", self._on_ping)
        self.on("secrets.provide", self._on_secrets)

    def on(self, type_: str, handler: Handler) -> None:
        self._handlers[type_] = handler

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("server not started")
        return self._port

    def secret(self, name: str) -> str | None:
        return self._secrets.get(name)

    # --- lifecycle -------------------------------------------------------------
    async def start(self) -> int:
        self._server = await serve(
            self._handle,
            "127.0.0.1",
            0,
            process_request=self._auth,
            max_size=8 * 1024 * 1024,
            ping_interval=20,
            ping_timeout=20,
        )
        sock = next(iter(self._server.sockets))
        self._port = int(sock.getsockname()[1])
        write_ipc_file(self._ipc_file, self._port, self._token)
        log.info("ipc listening", extra={"port": self._port})
        return self._port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            data = json.loads(self._ipc_file.read_text())
            if data.get("pid") == os.getpid():
                self._ipc_file.unlink()
        except (FileNotFoundError, json.JSONDecodeError):
            pass

    async def broadcast(self, type_: str, payload: object, **kw: str | None) -> None:
        raw = encode(type_, payload, **kw)  # type: ignore[arg-type]
        for conn in list(self.connections):
            try:
                await conn.send(raw)
            except ConnectionClosed:
                pass

    # --- connection handling ---------------------------------------------------
    def _auth(self, connection: ServerConnection, request: Request) -> Response | None:
        header = request.headers.get("Authorization", "")
        scheme, _, presented = header.partition(" ")
        ok = scheme == "Bearer" and hmac.compare_digest(presented.encode(), self._token.encode())
        if not ok:
            log.warning("ipc auth rejected", extra={"remote": str(connection.remote_address)})
            return connection.respond(http.HTTPStatus.UNAUTHORIZED, "unauthorized\n")
        return None

    async def _handle(self, conn: ServerConnection) -> None:
        self.connections.add(conn)
        log.info("ipc client connected", extra={"clients": len(self.connections)})
        try:
            async for raw in conn:
                await self._dispatch(raw, conn)
        except ConnectionClosed:
            pass
        finally:
            self.connections.discard(conn)
            log.info("ipc client disconnected", extra={"clients": len(self.connections)})

    async def _dispatch(self, raw: str | bytes, conn: ServerConnection) -> None:
        try:
            msg = decode(raw)
        except CodecError as e:
            log.warning("ipc bad message", extra={"code": e.code, "detail": e.message})
            await conn.send(encode("error", {"code": e.code, "message": e.message}, reply_to=e.ref_id))
            return
        handler = self._handlers.get(msg.type)
        with tracer().start_as_current_span(f"ipc.recv {msg.type}") as span:
            span.set_attribute("voxos.msg_id", msg.id)
            if msg.envelope.task_id:
                span.set_attribute("voxos.task_id", msg.envelope.task_id)
            if handler is None:
                log.info("ipc message has no handler yet", extra={"type": msg.type})
                return
            await handler(msg, conn)

    async def _on_ping(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, HealthPing)
        pong = HealthPong(
            seq=msg.payload.seq,
            version=__version__,
            uptime_s=round(time.monotonic() - self._started, 3),
            mode=self._mode,
        )
        await conn.send(encode("health.pong", pong, reply_to=msg.id))

    async def _on_secrets(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, SecretsProvide)
        self._secrets.update(msg.payload.secrets)
        log.info("secrets received", extra={"names": sorted(msg.payload.secrets)})


async def run_until(server: BrainServer, stop: asyncio.Event) -> None:
    await server.start()
    try:
        await stop.wait()
    finally:
        await server.stop()
