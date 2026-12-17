"""`python -m voxos_brain mcp`: VoxOS as an MCP server for other agents (ADR-0031, MIGRATE §4 P1).

Claude Code, Codex or Cursor start this over stdio. Each tool forwards to the running brain's owner-only
control socket (`voxos_brain.control`), so tasks go through exactly what a typed command goes through: the
fast path or the planner, risk and decision gates, and the app's guard in the mode the user chose (Guide and
Dry-run never act). Questions and confirmations go to the user in the app: a caller can't approve anything.
Nothing here chooses a model, a provider or a mode. Uses the official MCP Python SDK (`mcp`, extra `mcp`;
all protocol revisions from 2024-11-05 to 2026-07-28, see docs/DEPENDENCIES.md).

    claude mcp add voxos -- /path/to/VoxOS/brain/.venv/bin/python -m voxos_brain mcp
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from voxos_brain import __version__, control
from voxos_brain.config import support_dir

INSTRUCTIONS = (
    "VoxOS operates this Mac for its user by voice or text. run_task gives it a command in plain words "
    "(English, Hindi or Hinglish), e.g. 'open Notes and write: buy milk'. It acts in the app in front "
    "unless bundle_id names one, in the mode the user chose (Guide and Dry run only show steps). Risky "
    "steps ask the user in the VoxOS app; you can't approve them. One task at a time: poll task_status, "
    "or pass wait_s. observe lists what is on screen (redacted text, no pixels)."
)


async def _call(home: Path, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    from mcp.server.mcpserver.exceptions import ToolError

    try:
        return dict(await control.call(home, method, params))
    except control.ControlError as e:
        raise ToolError(f"{e.code}: {e.message}") from e
    except (FileNotFoundError, ConnectionRefusedError) as e:
        raise ToolError("not_running: VoxOS isn't running (start VoxOS.app first)") from e


def build(home: Path | None = None) -> Any:
    """The MCP server with VoxOS's tools (separate from `run` so tests can call the tools)."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    home = home or support_dir()
    server = MCPServer(name="voxos", title="VoxOS", version=__version__, instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(
        name="voxos_status",
        description=(
            "Is VoxOS running, which acting mode the user chose, and whether a task is running or "
            "waiting for the user."
        ),
        annotations=read_only,
    )
    async def voxos_status() -> dict[str, Any]:
        return await _call(home, "status")

    @server.tool(
        name="voxos_observe",
        description=(
            "What is on screen in the app in front (or bundle_id): a short list of elements (role, "
            "title, label, value), redacted; never pixels or password values."
        ),
        annotations=read_only,
    )
    async def voxos_observe(bundle_id: str | None = None) -> dict[str, Any]:
        return await _call(home, "observe", {"bundle_id": bundle_id} if bundle_id else {})

    @server.tool(
        name="voxos_run_task",
        description=(
            "Give VoxOS a command in plain words. It runs with the user's safety rules: risky steps "
            "ask the user in the app. Returns a task_id; pass wait_s (≤ 120) to wait for the result."
        ),
        annotations=ToolAnnotations(destructiveHint=True, openWorldHint=False),
    )
    async def voxos_run_task(
        text: str, bundle_id: str | None = None, wait_s: float | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"text": text}
        if bundle_id:
            params["bundle_id"] = bundle_id
        if wait_s:
            params["wait_s"] = wait_s
        return await _call(home, "run_task", params)

    @server.tool(
        name="voxos_task_status",
        description=("Status, outcome and message of a task started with voxos_run_task."),
        annotations=read_only,
    )
    async def voxos_task_status(task_id: str) -> dict[str, Any]:
        return await _call(home, "task_status", {"task_id": task_id})

    @server.tool(
        name="voxos_tasks",
        description="The last few tasks and whether one is running or paused.",
        annotations=read_only,
    )
    async def voxos_tasks() -> dict[str, Any]:
        return await _call(home, "tasks")

    @server.tool(
        name="voxos_stop",
        description=("Stop the running task (it stops before its next step; nothing more is done)."),
        annotations=ToolAnnotations(idempotentHint=True, openWorldHint=False),
    )
    async def voxos_stop() -> dict[str, Any]:
        return await _call(home, "stop")

    return server


def run() -> None:
    build().run("stdio")
