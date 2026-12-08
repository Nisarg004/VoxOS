"""Where the brain's eyes and hands point (PRD §4.3 execution ladder, ADR-0014).

Every perception and every action of the loops goes through `Senses`. For the VoxOS Chrome (when the browser
tier is connected) it reads the DOM and acts over CDP (T3); for every other app it asks the app (AX, T0/T2).
A T3 action is performed only after the app's guard admits it (`act.authorize`: pause, hold, preview, rate
limit), so the kill switch and the preview rule hold on both paths.
"""

from __future__ import annotations

import asyncio

from voxos_brain.brain.perception import DEFAULT_TIMEOUT_S, PerceptionFailed, perceive
from voxos_brain.brain.vision import VisionTools
from voxos_brain.browser.session import BrowserSession
from voxos_brain.ipc.server import BrainServer
from voxos_brain.memory.tiers import TierMemory
from voxos_brain.schemas.generated.common import ActionType, ElementQuery, Rect, Tier
from voxos_brain.schemas.generated.ipc.act_execute import ActExecute
from voxos_brain.schemas.generated.ipc.act_result import ActResult
from voxos_brain.schemas.generated.ipc.error import ErrorMessage
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult

# Actions the app keeps doing even for the browser: scripting, app launch, the clipboard.
APP_ONLY = {ActionType.applescript}


class Senses:
    def __init__(
        self, server: BrainServer, browser: BrowserSession | None = None, vision: VisionTools | None = None
    ) -> None:
        self.server = server
        self.browser = browser
        # The vision tier (T4, ADR-0015); None = off.
        self.vision = vision
        # Per-app tier preference (ADR-0015); None = not learned.
        self.tier_memory: TierMemory | None = None
        # False when the task's app is a Chrome window that is not the VoxOS Chrome (same bundle id).
        self.dom_allowed = True

    def dom(self, bundle_id: str | None) -> bool:
        """True when this app is served by the browser tier."""
        b = self.browser
        return (
            self.dom_allowed
            and b is not None
            and bundle_id is not None
            and bundle_id == b.bundle_id
            and b.connected
        )

    def is_browser_pid(self, pid: int | None) -> bool:
        b = self.browser
        return b is not None and pid is not None and b.endpoint.pid == pid

    def tier(self, bundle_id: str | None) -> Tier | None:
        return Tier.T3 if self.dom(bundle_id) else None

    async def perceive(
        self,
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
        reveal: bool = False,
    ) -> PerceiveResult:
        """`reveal` (browser tier only): scroll the first located element into view before reading."""
        if self.dom(bundle_id):
            assert self.browser is not None
            try:
                return await asyncio.wait_for(
                    self.browser.perceive(
                        goal=goal,
                        settle=settle,
                        include_text_bearing=include_text_bearing,
                        max_candidates=max_candidates,
                        locate_queries=locate,
                        reveal=reveal,
                    ),
                    timeout,
                )
            except TimeoutError as e:
                raise PerceptionFailed("perceive.timeout", "DOM perception timed out") from e
            except Exception as e:  # Playwright errors: the page is gone, the browser closed
                raise PerceptionFailed("perceive.dom_failed", f"{type(e).__name__}: {e}") from e
        return await perceive(
            self.server,
            scope=scope,
            goal=goal,
            bundle_id=bundle_id,
            settle=settle,
            include_text_bearing=include_text_bearing,
            max_candidates=max_candidates,
            region=region,
            locate=locate,
            task_id=task_id,
            step_id=step_id,
            timeout=timeout,
        )

    def _dom_action(self, request: ActExecute, bundle_id: str | None) -> bool:
        a = request.action
        if not self.dom(bundle_id) or a.type in APP_ONLY:
            return False
        if a.type == ActionType.open and not a.url:
            return False  # opening an app or a file: T0 in the app
        if a.type == ActionType.read and a.target is None:
            return False  # the clipboard
        return True

    async def execute(
        self,
        request: ActExecute,
        *,
        bundle_id: str | None,
        timeout: float,
        task_id: str | None = None,
        step_id: str | None = None,
        cancel: asyncio.Event | None = None,
    ) -> ActResult | ErrorMessage:
        """Perform one action: in the browser (after `act.authorize`) or in the app (`act.execute`)."""
        if self._dom_action(request, bundle_id):
            assert self.browser is not None
            req = request.model_copy(update={"tier": Tier.T3})
            reply = await self.server.request(
                "act.authorize", req, timeout=timeout, task_id=task_id, step_id=step_id
            )
            if isinstance(reply.payload, ErrorMessage):
                return reply.payload
            assert isinstance(reply.payload, ActResult)
            if not reply.payload.ok:
                return reply.payload
            return await self.browser.perform(req, timeout_s=max(timeout - 5, 1), cancel=cancel)
        reply = await self.server.request(
            "act.execute", request, timeout=timeout, task_id=task_id, step_id=step_id
        )
        assert isinstance(reply.payload, ActResult | ErrorMessage)
        return reply.payload
