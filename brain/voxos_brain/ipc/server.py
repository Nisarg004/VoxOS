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
from voxos_brain.schemas.generated.common import ActingMode
from voxos_brain.schemas.generated.ipc.health_ping import HealthPing
from voxos_brain.schemas.generated.ipc.health_pong import HealthPong
from voxos_brain.schemas.generated.ipc.mode_state import ModeState
from voxos_brain.schemas.generated.ipc.secrets_provide import SecretsProvide
from voxos_brain.telemetry.tracing import tracer

log = logging.getLogger("voxos.ipc")

Handler = Callable[[Message, ServerConnection], Awaitable[None]]
PROTOCOL_VERSION = 1


class NoClientError(RuntimeError):
    """No app is connected, so a brain → app request can't be sent."""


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
        # Dev/test only (ipc/attach.py): the pid of an app attached to this brain, e.g. to signal it.
        self.attached_pid: int | None = None
        self._started = time.monotonic()
        self._handlers: dict[str, Handler] = {}
        # Insertion-ordered (a dict used as an ordered set): requests go to the most recent connection.
        self.connections: dict[ServerConnection, None] = {}
        self._port: int | None = None
        # Secrets from the Keychain, held in memory only (PRD §8). Never logged.
        self._secrets: dict[str, str] = {}
        # brain → app requests waiting for the message whose reply_to is their id.
        self._pending: dict[str, asyncio.Future[Message]] = {}
        self._client_connected = asyncio.Event()
        # The acting mode the app enforces (ADR-0030), from its latest mode.state. Background until it says.
        self.acting_mode: ActingMode = ActingMode.background
        self.drive_allowed = False
        self.on("health.ping", self._on_ping)
        self.on("secrets.provide", self._on_secrets)
        self.on("mode.state", self._on_mode)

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

    async def wait_for_client(self, timeout: float) -> None:
        """Wait until the app is connected (TimeoutError otherwise)."""
        await asyncio.wait_for(self._client_connected.wait(), timeout)

    async def request(
        self,
        type_: str,
        payload: object,
        *,
        timeout: float = 5.0,
        task_id: str | None = None,
        step_id: str | None = None,
    ) -> Message:
        """Send a brain → app message and wait for its reply (the message with reply_to = its id).

        The reply may be an `error` envelope; callers check `reply.type`.
        Raises NoClientError if no app is connected, TimeoutError if no reply arrives in time.
        """
        if not self.connections:
            raise NoClientError(f"no app connected for {type_}")
        conn = next(reversed(list(self.connections)))
        raw = encode(type_, payload, task_id=task_id, step_id=step_id)  # type: ignore[arg-type]
        msg_id = json.loads(raw)["id"]
        fut: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        try:
            await conn.send(raw)
            return await asyncio.wait_for(fut, timeout)
        except ConnectionClosed as e:
            raise NoClientError(f"app disconnected during {type_}") from e
        finally:
            self._pending.pop(msg_id, None)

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
        self.connections[conn] = None
        self._client_connected.set()
        log.info("ipc client connected", extra={"clients": len(self.connections)})
        try:
            async for raw in conn:
                await self._dispatch(raw, conn)
        except ConnectionClosed:
            pass
        finally:
            self.connections.pop(conn, None)
            if not self.connections:
                self._client_connected.clear()
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(NoClientError("app disconnected"))
            log.info("ipc client disconnected", extra={"clients": len(self.connections)})

    async def _dispatch(self, raw: str | bytes, conn: ServerConnection) -> None:
        try:
            msg = decode(raw)
        except CodecError as e:
            log.warning("ipc bad message", extra={"code": e.code, "detail": e.message})
            await conn.send(encode("error", {"code": e.code, "message": e.message}, reply_to=e.ref_id))
            return
        waiting = self._pending.get(msg.envelope.reply_to or "")
        if waiting is not None and not waiting.done():
            waiting.set_result(msg)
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

    @property
    def show_only(self) -> bool:
        """Dry-run and Guide: tasks show their steps and never act (the app refuses them anyway)."""
        return self.acting_mode in (ActingMode.dry_run, ActingMode.guide)

    async def _on_mode(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, ModeState)
        self.acting_mode, self.drive_allowed = msg.payload.mode, msg.payload.drive_allowed
        log.info("acting mode", extra={"mode": self.acting_mode.value, "drive_allowed": self.drive_allowed})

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
