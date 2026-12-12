"""L3 conversation (PRD §5.1): confirm / choose / handoff / clarify.

`Conversation` is what the task loop talks to. `IPCConversation` sends `confirm.request`, `choice.request` and
`handoff.request` to the app and waits for the matching `user.response`. A timeout always means cancel,
never yes (confirm_request.json). Evals use a simulated user (evals/runner) and the CLI a terminal prompt.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Protocol

from websockets.asyncio.server import ServerConnection

from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.request_closed import RequestClosed, RequestOutcome
from voxos_brain.schemas.generated.ipc.speak import Speak
from voxos_brain.schemas.generated.ipc.user_response import UserResponse, UserResponseKind

if TYPE_CHECKING:
    from voxos_brain.trust.audit import AuditLog

log = logging.getLogger("voxos.loop.conversation")


class Conversation(Protocol):
    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        """True only on an explicit yes."""
        ...

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        """The chosen option id, or None (rejected / cancelled / timed out)."""
        ...

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        """True when the user says they did it and VoxOS may continue."""
        ...

    async def tell(self, text: str, *, task_id: str) -> None:
        """A final message (answer, explanation of a stop)."""
        ...


class IPCConversation:
    def __init__(
        self, server: BrainServer, *, timeout_s: float = 30.0, handoff_timeout_s: float = 600.0
    ) -> None:
        self.server = server
        self.timeout_s = timeout_s
        self.handoff_timeout_s = handoff_timeout_s
        self._waiting: dict[str, asyncio.Future[UserResponse]] = {}
        server.on("user.response", self._on_response)

    async def _on_response(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, UserResponse)
        fut = self._waiting.get(msg.payload.request_id)
        if fut is not None and not fut.done():
            fut.set_result(msg.payload)

    async def _ask(
        self, type_: str, payload: object, request_id: str, task_id: str, timeout: float
    ) -> UserResponse | None:
        fut: asyncio.Future[UserResponse] = asyncio.get_running_loop().create_future()
        self._waiting[request_id] = fut
        closed = RequestClosed(request_id=request_id, outcome=RequestOutcome.cancelled)
        try:
            await self.server.broadcast(type_, payload, task_id=task_id)
            r = await asyncio.wait_for(fut, timeout)
            closed = RequestClosed(
                request_id=request_id, outcome=RequestOutcome.answered, kind=r.kind, via=r.via
            )
            return r
        except TimeoutError:
            log.info("no answer; treated as cancel", extra={"type": type_})
            closed = RequestClosed(request_id=request_id, outcome=RequestOutcome.timeout)
            return None
        finally:
            self._waiting.pop(request_id, None)
            # The app's card closes on this, whoever answered (a spoken answer, a click, nobody).
            with contextlib.suppress(Exception):
                await self.server.broadcast("request.closed", closed, task_id=task_id)

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        timeout = (req.timeout_ms or self.timeout_s * 1000) / 1000
        r = await self._ask("confirm.request", req, req.request_id, task_id, timeout)
        return r is not None and r.kind == UserResponseKind.confirm

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        r = await self._ask("choice.request", req, req.request_id, task_id, self.timeout_s)
        if r is None or r.kind != UserResponseKind.choice or not r.choice_id:
            return None
        return r.choice_id if any(o.id == r.choice_id for o in req.options) else None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        r = await self._ask("handoff.request", req, req.request_id, task_id, self.handoff_timeout_s)
        return r is not None and r.kind == UserResponseKind.handoff_done

    async def tell(self, text: str, *, task_id: str) -> None:
        await self.server.broadcast("speak", Speak(text=text), task_id=task_id)


class AuditedConversation:
    """Records every question and answer in the audit log (ADR-0018). Used for skill replays and batch
    runs, whose confirmations do not go through the task loop's own audit records."""

    def __init__(self, inner: Conversation, audit: AuditLog, *, source: str) -> None:
        self.inner = inner
        self.audit = audit
        self.source = source  # "skill" | "batch"

    def _record(self, kind: str, task_id: str, data: dict[str, object]) -> None:
        try:
            self.audit.append(kind, {"source": self.source, **data}, task_id=task_id, actor="user")
        except Exception:
            log.exception("audit append failed", extra={"kind": kind})

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        ok = await self.inner.confirm(req, task_id=task_id)
        self._record(
            "confirm",
            task_id,
            {
                "kind": req.kind.value if req.kind else None,
                "title": req.title,
                "risk": req.risk.value if req.risk else None,
                "readback": [{"label": f.label, "value": f.value} for f in req.readback],
                "confirmed": ok,
            },
        )
        return ok

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        chosen = await self.inner.choose(req, task_id=task_id)
        self._record(
            "choice",
            task_id,
            {"question": req.question, "options": [o.label for o in req.options], "chosen": chosen},
        )
        return chosen

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        done = await self.inner.handoff(req, task_id=task_id)
        self._record("handoff", task_id, {"reason": req.reason.value, "message": req.message, "done": done})
        return done

    async def tell(self, text: str, *, task_id: str) -> None:
        await self.inner.tell(text, task_id=task_id)
