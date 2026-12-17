"""Owner-only local control channel (ADR-0031): how another agent reaches the running brain.

The app is the brain's one WebSocket client: the brain sends its requests (perceive, act) to the latest
connection, so a second client would take that channel over. Other local programs (the `mcp` stdio server
that Claude Code, Codex or Cursor start) talk to this unix socket instead: `<support>/control.sock`, mode
0600 inside the 0700 support directory, so only this user can connect. One JSON object per line each way:

    → {"id": 1, "method": "run_task", "params": {"text": "Notes kholo"}}
    ← {"id": 1, "result": {"task_id": "t-mcp-…", "status": "running"}}

Methods: `status`, `run_task`, `task_status`, `tasks`, `stop`, `observe`. A task runs exactly like a typed
command: `VoiceService` → `TaskRunner` → risk + decision gates → the app's guard, in the mode the user
chose. Confirmations and handoffs go to the user in the app; a caller can't answer them. Every task is
audited with actor `mcp`. Nothing here picks a model, a provider or a mode: those stay the user's."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any

from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.server import NoClientError
from voxos_brain.loops.task import TaskResult
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.trust.redaction import redact
from voxos_brain.voice.service import VoiceService

log = logging.getLogger("voxos.control")

SOCKET_NAME = "control.sock"
MAX_LINE = 64 * 1024
MAX_TEXT = 2000  # characters in a command
OBSERVE_MAX = 40  # elements returned by observe
CONFIRM_TIMEOUT_MS = 120_000  # the user's answer to "allow this task?"; no answer = no


class ControlError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def socket_path(home: Path) -> Path:
    return home / SOCKET_NAME


def result_view(res: TaskResult) -> dict[str, Any]:
    return {
        "task_id": res.task_id,
        "status": res.status.value,
        "outcome": res.outcome,
        "message": redact(res.message),
        "steps": len(res.steps),
        "planner_calls": res.planner_calls,
    }


class ControlServer:
    def __init__(self, voice: VoiceService, home: Path) -> None:
        self.voice = voice
        self.path = socket_path(home)
        self._server: asyncio.AbstractServer | None = None
        self._inode: int | None = None
        # Tasks this channel started: callers see and stop only these, never the user's own.
        self.started: list[str] = []

    async def start(self) -> Path:
        if self.path.exists():
            try:
                _r, w = await asyncio.wait_for(asyncio.open_unix_connection(str(self.path)), timeout=1)
            except (OSError, TimeoutError):
                self.path.unlink()  # a socket left by a crashed brain
            else:
                w.close()
                raise OSError(f"another brain is serving {self.path}")
        old = os.umask(0o177)
        try:
            self._server = await asyncio.start_unix_server(self._handle, path=str(self.path), limit=MAX_LINE)
        finally:
            os.umask(old)
        self.path.chmod(0o600)
        self._inode = self.path.stat().st_ino
        log.info("control channel ready", extra={"path": str(self.path)})
        return self.path

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        with contextlib.suppress(FileNotFoundError):
            if self._inode is not None and self.path.stat().st_ino == self._inode:
                self.path.unlink()  # never another brain's socket

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                reply = await self.dispatch_line(line)
                writer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
                await writer.drain()
        except (ConnectionError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def dispatch_line(self, line: bytes) -> dict[str, Any]:
        rid: Any = None
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or not isinstance(req.get("method"), str):
                raise ControlError("bad_request", 'expected {"id", "method", "params"}')
            rid = req.get("id")
            params = req.get("params") or {}
            if not isinstance(params, dict):
                raise ControlError("bad_request", "params must be an object")
            return {"id": rid, "result": await self.call(req["method"], params)}
        except ControlError as e:
            return {"id": rid, "error": {"code": e.code, "message": e.message}}
        except json.JSONDecodeError:
            return {"id": rid, "error": {"code": "bad_request", "message": "not JSON"}}
        except Exception as e:  # never let a caller crash the brain
            log.exception("control call failed")
            return {"id": rid, "error": {"code": "internal", "message": type(e).__name__}}

    async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        handler = {
            "status": self._status,
            "run_task": self._run_task,
            "task_status": self._task_status,
            "tasks": self._tasks,
            "stop": self._stop,
            "observe": self._observe,
        }.get(method)
        if handler is None:
            raise ControlError("unknown_method", f"no method {method!r}")
        return await handler(params)

    # ------------------------------------------------------------------ consent + audit
    async def _user_allows(self, text: str, bundle_id: str) -> bool:
        """Every task another agent asks for is confirmed by the user in the app first (ADR-0031)."""
        req = ConfirmRequest(
            request_id=f"mcp-{uuid.uuid4().hex[:8]}",
            title="Another app on this Mac asks VoxOS to do this",
            kind=ConfirmKind.requests,
            risk=Risk.medium,
            readback=[
                ReadbackField(label="Asked by", value="an MCP client (e.g. Claude Code, Codex, Cursor)"),
                ReadbackField(label="Command", value=str(redact(text))[:300]),
                ReadbackField(label="In app", value=bundle_id),
            ],
            timeout_ms=CONFIRM_TIMEOUT_MS,
        )
        task_id = f"mcp-ask-{uuid.uuid4().hex[:6]}"
        ok = bool(await self.voice.conversation.confirm(req, task_id=task_id))
        self._audit("mcp_request", {"command": text, "bundle_id": bundle_id, "allowed": ok})
        return ok

    def _audit(self, kind: str, data: dict[str, Any]) -> None:
        session = self.voice._session
        audit = getattr(session, "audit", None)
        if audit is None:
            log.info(kind, extra={k: v for k, v in data.items() if k != "command"})
            return
        try:
            audit.append(kind, data, actor="mcp")
        except Exception:
            log.exception("audit failed")

    # ------------------------------------------------------------------ methods
    async def _status(self, _p: dict[str, Any]) -> dict[str, Any]:
        v = self.voice
        return {
            "app_connected": bool(v.server.connections),
            "acting_mode": v.server.acting_mode.value,
            "running": v.running,
            "task_id": v.current_task_id if v.running and v.current_task_id in self.started else None,
            "busy": v.running
            or v.conversation.pending is not None
            or v.teach.active
            or v.paused_task is not None,
        }

    async def _run_task(self, p: dict[str, Any]) -> dict[str, Any]:
        text = p.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ControlError("bad_request", "text is required")
        if len(text) > MAX_TEXT:
            raise ControlError("bad_request", f"text longer than {MAX_TEXT} characters")
        if not self.voice.server.connections:
            raise ControlError("no_app", "VoxOS.app is not connected to this brain")
        bundle_id = p.get("bundle_id")
        if not isinstance(bundle_id, str) or not bundle_id.strip():
            # Never "the app in front": for the caller that is usually its own terminal or editor.
            raise ControlError(
                "bad_request", "bundle_id is required (the app to work in, e.g. com.apple.Notes)"
            )
        v = self.voice
        if v.running or v.conversation.pending is not None or v.teach.active or v.paused_task is not None:
            raise ControlError(
                "busy",
                "the user's task, question, teach recording or paused task comes first; try again later",
            )
        text = text.strip()
        if not await self._user_allows(text, bundle_id.strip()):
            raise ControlError("declined", "the user did not allow this task")
        task_id = f"t-mcp-{uuid.uuid4().hex[:10]}"
        started = await v._start(
            text, spoken=False, bundle_id=bundle_id.strip(), task_id=task_id, actor="mcp"
        )
        if not started:
            raise ControlError("busy", "a task is already running")
        self.started = [*self.started[-49:], task_id]
        wait = p.get("wait_s")
        if isinstance(wait, int | float) and wait > 0 and self.voice.task is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.voice.task), timeout=min(float(wait), 120.0))
            return await self._task_status({"task_id": task_id})
        return {"task_id": task_id, "status": "running"}

    async def _task_status(self, p: dict[str, Any]) -> dict[str, Any]:
        task_id = p.get("task_id")
        if not isinstance(task_id, str):
            raise ControlError("bad_request", "task_id is required")
        if task_id not in self.started:
            raise ControlError("not_found", f"no task {task_id} started here")
        v = self.voice
        if v.running and v.current_task_id == task_id:
            return {"task_id": task_id, "status": TaskStatus.running.value}
        for res in reversed(v.results):
            if res.task_id == task_id:
                return result_view(res)
        session = v._session
        if session is not None:
            loaded = session.store.load(task_id)
            if loaded is not None:
                _state, status, message = loaded
                return {"task_id": task_id, "status": status, "message": redact(message or "")}
        raise ControlError("not_found", f"no task {task_id}")

    async def _tasks(self, _p: dict[str, Any]) -> dict[str, Any]:
        v = self.voice
        mine = [result_view(r) for r in reversed(v.results) if r.task_id in self.started]
        running = v.current_task_id if v.running and v.current_task_id in self.started else None
        return {"recent": mine, "running": running}

    async def _stop(self, _p: dict[str, Any]) -> dict[str, Any]:
        v = self.voice
        session = v._session
        if not v.running or session is None or v.current_task_id not in self.started:
            return {"stopped": False, "reason": "no task started here is running"}
        v._stop_requested = True
        session.runner.interrupt("stop_button")
        return {"stopped": True}

    async def _observe(self, p: dict[str, Any]) -> dict[str, Any]:
        """The app in front (or `bundle_id`) as a short element list, redacted: what the planner would see,
        never pixels, never secure values."""
        bundle_id = p.get("bundle_id") if isinstance(p.get("bundle_id"), str) else None
        self._audit("mcp_observe", {"bundle_id": bundle_id})
        try:
            r = await Senses(self.voice.server).perceive(
                bundle_id=bundle_id, settle=True, max_candidates=OBSERVE_MAX, timeout=5
            )
        except (PerceptionFailed, TimeoutError, NoClientError) as e:
            raise ControlError("perception_failed", getattr(e, "code", type(e).__name__)) from e
        elements = []
        for c in r.candidates[:OBSERVE_MAX]:
            item: dict[str, Any] = {"role": c.role}
            for key in ("title", "label", "value"):
                val = getattr(c, key, None)
                if val:
                    item[key] = redact(str(val))[:120]
            if getattr(c, "enabled", True) is False:
                item["enabled"] = False
            elements.append(item)
        app = r.app.model_dump(exclude_none=True, mode="json") if getattr(r, "app", None) else {}
        app.pop("pid", None)
        return {
            "app": app,
            "acting_mode": self.voice.server.acting_mode.value,
            "elements": elements,
        }


async def call(home: Path, method: str, params: dict[str, Any] | None = None, timeout: float = 190) -> Any:
    """Client side (used by the MCP server): one request on the control socket."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_unix_connection(str(socket_path(home)), limit=MAX_LINE * 16), timeout=5
    )
    try:
        req = {"id": 1, "method": method, "params": params or {}}
        writer.write((json.dumps(req) + "\n").encode())
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not line:
            raise ControlError("closed", "the brain closed the connection")
        reply = json.loads(line)
        if "error" in reply:
            err = reply["error"]
            raise ControlError(err.get("code", "error"), err.get("message", ""))
        return reply["result"]
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
