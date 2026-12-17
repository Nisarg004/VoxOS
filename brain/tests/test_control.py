"""The owner-only control channel and the MCP server on top of it (ADR-0031)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from voxos_brain import control
from voxos_brain.control import ControlError, ControlServer
from voxos_brain.loops.task import TaskResult
from voxos_brain.schemas.generated.common import ActingMode
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus


@dataclass
class FakeServer:
    connections: dict[object, None] = field(default_factory=lambda: {object(): None})
    acting_mode: ActingMode = ActingMode.background


@dataclass
class FakeConversation:
    pending: object | None = None


class FakeRunner:
    def __init__(self) -> None:
        self.interrupted: list[str] = []

    def interrupt(self, reason: str) -> None:
        self.interrupted.append(reason)


@dataclass
class FakeSession:
    runner: FakeRunner = field(default_factory=FakeRunner)
    store: Any = None


class FakeVoice:
    """The parts of VoiceService the control channel uses."""

    def __init__(self) -> None:
        self.server = FakeServer()
        self.conversation = FakeConversation()
        self.results: list[TaskResult] = []
        self.task: asyncio.Task[TaskResult] | None = None
        self.current_task_id: str | None = None
        self.paused_task: str | None = None
        self._session: FakeSession | None = FakeSession()
        self._stop_requested = False
        self.started: list[dict[str, Any]] = []
        self.finish = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def _start(self, text: str, **kw: Any) -> bool:
        if self.running:
            return False
        self.started.append({"text": text, **kw})
        self.current_task_id = kw["task_id"]

        async def run() -> TaskResult:
            await self.finish.wait()
            res = TaskResult(kw["task_id"], TaskStatus.done, "done", message="Done. Mail sent to a@b.com")
            self.results.append(res)
            return res

        self.task = asyncio.create_task(run())
        return True


@asynccontextmanager
async def running(voice: FakeVoice) -> AsyncIterator[tuple[ControlServer, Path]]:
    home = Path(tempfile.mkdtemp(prefix="vx"))  # unix socket paths are limited to 104 bytes on macOS
    srv = ControlServer(voice, home)  # type: ignore[arg-type]
    await srv.start()
    try:
        yield srv, home
    finally:
        await srv.stop()


async def test_socket_is_owner_only_and_removed_on_stop() -> None:
    async with running(FakeVoice()) as (srv, home):
        mode = stat.S_IMODE(os.stat(srv.path).st_mode)
        assert mode == 0o600 and stat.S_ISSOCK(os.stat(srv.path).st_mode)
    assert not (home / "control.sock").exists()


async def test_status_over_the_socket() -> None:
    voice = FakeVoice()
    voice.server.acting_mode = ActingMode.guide
    async with running(voice) as (_srv, home):
        status = await control.call(home, "status")
    assert status == {
        "app_connected": True,
        "acting_mode": "guide",
        "running": False,
        "task_id": None,
        "paused_task": None,
        "waiting_for_user": False,
    }


async def test_run_task_goes_through_the_voice_service_as_mcp() -> None:
    voice = FakeVoice()
    async with running(voice) as (_srv, home):
        started = await control.call(
            home, "run_task", {"text": "  Notes kholo  ", "bundle_id": "com.apple.Notes"}
        )
        assert started["status"] == "running" and started["task_id"].startswith("t-mcp-")
        assert voice.started == [
            {
                "text": "Notes kholo",
                "spoken": False,
                "bundle_id": "com.apple.Notes",
                "task_id": started["task_id"],
                "actor": "mcp",
            }
        ]
        assert (await control.call(home, "task_status", {"task_id": started["task_id"]}))[
            "status"
        ] == "running"
        with pytest.raises(ControlError) as busy:
            await control.call(home, "run_task", {"text": "again"})
        assert busy.value.code == "busy"
        voice.finish.set()
        await asyncio.sleep(0.05)
        done = await control.call(home, "task_status", {"task_id": started["task_id"]})
    assert done["status"] == "done" and done["outcome"] == "done"
    assert "a@b.com" not in done["message"], "results are redacted for the caller"


async def test_run_task_can_wait_for_the_result() -> None:
    voice = FakeVoice()
    async with running(voice) as (_srv, home):

        async def finish_soon() -> None:
            await asyncio.sleep(0.1)
            voice.finish.set()

        asyncio.get_running_loop().create_task(finish_soon())
        res = await control.call(home, "run_task", {"text": "open Notes", "wait_s": 5})
    assert res["status"] == "done"


@pytest.mark.parametrize(
    ("setup", "params", "code"),
    [
        (lambda v: None, {}, "bad_request"),
        (lambda v: None, {"text": "x" * 2001}, "bad_request"),
        (lambda v: v.server.connections.clear(), {"text": "open Notes"}, "no_app"),
        (lambda v: setattr(v.conversation, "pending", object()), {"text": "open Notes"}, "busy"),
    ],
)
async def test_run_task_refusals(setup: Any, params: dict[str, Any], code: str) -> None:
    voice = FakeVoice()
    setup(voice)
    async with running(voice) as (_srv, home):
        with pytest.raises(ControlError) as e:
            await control.call(home, "run_task", params)
    assert e.value.code == code and voice.started == []


async def test_stop_interrupts_only_a_running_task() -> None:
    voice = FakeVoice()
    async with running(voice) as (_srv, home):
        assert (await control.call(home, "stop"))["stopped"] is False
        await control.call(home, "run_task", {"text": "open Notes"})
        assert (await control.call(home, "stop"))["stopped"] is True
        voice.finish.set()
    assert voice._session is not None and voice._session.runner.interrupted == ["stop_button"]
    assert voice._stop_requested


async def test_bad_lines_get_errors_and_never_crash() -> None:
    voice = FakeVoice()
    async with running(voice) as (srv, home):
        reader, writer = await asyncio.open_unix_connection(str(srv.path))
        for line in (
            b"not json\n",
            b'{"id": 7, "method": "nope"}\n',
            b'{"id": 8, "method": "status", "params": 3}\n',
        ):
            writer.write(line)
            await writer.drain()
            reply = json.loads(await reader.readline())
            assert "error" in reply
        writer.close()
        assert (await control.call(home, "status"))["app_connected"]


async def test_no_brain_is_a_clear_error() -> None:
    home = Path(tempfile.mkdtemp(prefix="vx"))
    with pytest.raises(FileNotFoundError):
        await control.call(home, "status")


# ---------------------------------------------------------------------- MCP server (official SDK)
async def test_mcp_tools_forward_to_the_control_channel() -> None:
    pytest.importorskip("mcp")
    from voxos_brain.mcp_server import build

    voice = FakeVoice()
    async with running(voice) as (_srv, home):
        server = build(home)
        names = {t.name for t in await server.list_tools()}
        assert names == {
            "voxos_status",
            "voxos_observe",
            "voxos_run_task",
            "voxos_task_status",
            "voxos_tasks",
            "voxos_stop",
        }
        result = await server.call_tool("voxos_run_task", {"text": "open Notes"})
        assert not getattr(result, "is_error", getattr(result, "isError", False))
        text = json.dumps(result.model_dump(mode="json"))
        assert "t-mcp-" in text and voice.started[0]["actor"] == "mcp"
        voice.finish.set()


async def test_mcp_reports_a_missing_brain_as_a_tool_error() -> None:
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError

    from voxos_brain.mcp_server import build

    server = build(Path(tempfile.mkdtemp(prefix="vx")))
    # A ToolError is what the SDK request handler turns into an `isError: true` result for the client (a tool
    # execution error, not a protocol error: MCP spec, Tools).
    with pytest.raises(ToolError, match="not_running"):
        await server.call_tool("voxos_status", {})
