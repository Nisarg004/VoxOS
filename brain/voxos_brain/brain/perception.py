"""Asking the app for a fresh screen state (PRD §2.2 `perceive.request` → `perceive.result`, §4.2)."""

from __future__ import annotations

import asyncio
import logging

from voxos_brain.ipc.server import BrainServer
from voxos_brain.schemas.generated.common import ElementQuery, Rect
from voxos_brain.schemas.generated.ipc.error import ErrorMessage
from voxos_brain.schemas.generated.ipc.perceive_request import PerceiveRequest, PerceiveScope
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult

# Settle can take up to 2 s (PRD §4.2 rule 6) plus the walk itself.
DEFAULT_TIMEOUT_S = 6.0


log = logging.getLogger(__name__)


class PerceptionFailed(RuntimeError):
    """The app answered `error` (codes perceive.* in docs/IPC.md)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


async def perceive(
    server: BrainServer,
    *,
    scope: str = "window",
    goal: str | None = None,
    bundle_id: str | None = None,
    settle: bool = False,
    include_text_bearing: bool = False,
    max_candidates: int | None = None,
    region: Rect | None = None,
    locate: list[ElementQuery] | None = None,
    task_id: str | None = None,
    step_id: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> PerceiveResult:
    request = PerceiveRequest(
        scope=PerceiveScope(scope),
        goal=goal,
        bundle_id=bundle_id,
        settle=settle,
        include_text_bearing=include_text_bearing,
        max_candidates=max_candidates,
        region=region,
        locate=locate,
    )
    reply = await server.request(
        "perceive.request", request, timeout=timeout, task_id=task_id, step_id=step_id
    )
    if (
        isinstance(reply.payload, ErrorMessage)
        and reply.payload.code == "perceive.app_not_running"
        and bundle_id is not None
    ):
        # A running app is sometimes missing from the app's process list for a moment (PHASE_6 §"not
        # verified": unexplained, bench pid unchanged). One retry after 300 ms; a quit app still fails.
        log.warning("app not running: retrying once", extra={"bundle_id": bundle_id})
        await asyncio.sleep(0.3)
        reply = await server.request(
            "perceive.request", request, timeout=timeout, task_id=task_id, step_id=step_id
        )
    if isinstance(reply.payload, ErrorMessage):
        raise PerceptionFailed(reply.payload.code, reply.payload.message)
    if not isinstance(reply.payload, PerceiveResult):
        raise PerceptionFailed("perceive.bad_reply", f"unexpected reply type {reply.type}")
    return reply.payload
