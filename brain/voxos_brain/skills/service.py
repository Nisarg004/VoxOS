"""Teach mode in `serve` (flow E, ADR-0016): starts and stops teach sessions from voice, typed commands and
the app's Teach menu (`teach.control`), routes `teach.event`s to the session, turns push-to-talk utterances
into narration while recording, and runs review → validation when the user is done.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer, NoClientError
from voxos_brain.loops.conversation import Conversation
from voxos_brain.schemas.generated.ipc.teach_control import TeachControl, TeachControlAction
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent

from .store import SkillStore
from .teach import IPCReviewer, Reviewer, Teacher, TeachError, TeachOutcome, TeachSession

log = logging.getLogger("voxos.skills.service")

TEACH_CANCEL = re.compile(r"^\s*(?:cancel|discard)\b(?:\s+(?:teaching|recording|it|this))?", re.IGNORECASE)
TEACH_STOP = re.compile(
    r"^\s*(?:(?:stop|end|finish|done(?:\s+with)?)\s+(?:teaching|recording)|that'?s\s+it|that\s+is\s+it|ho\s+gaya|"
    r"bas|khatam|done|finished|sikhana\s+(?:band|khatam)|हो\s+गया|बस)\b",
    re.IGNORECASE,
)


def skills_dir(home: Path) -> Path:
    return home / "skills"


class TeachService:
    def __init__(
        self,
        server: BrainServer,
        conversation: Conversation,
        *,
        home: Path,
        say: Callable[[str], Awaitable[None]],
        reviewer: Reviewer | None = None,
        senses: Senses | None = None,
        preview_ms: int = 250,
    ) -> None:
        self.server = server
        self.say = say
        self.store = SkillStore(skills_dir(home))
        self.teacher = Teacher(
            server,
            self.store,
            conversation,
            reviewer or IPCReviewer(server),
            senses=senses,
            preview_ms=preview_ms,
        )
        self.session: TeachSession | None = None
        self.finishing: asyncio.Task[TeachOutcome] | None = None
        self.outcomes: list[TeachOutcome] = []
        server.on("teach.event", self._on_event)
        server.on("teach.control", self._on_control)

    @property
    def active(self) -> bool:
        return self.session is not None

    @property
    def busy(self) -> bool:
        return self.active or (self.finishing is not None and not self.finishing.done())

    async def _on_event(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, TeachEvent)
        if self.session is not None:
            self.session.on_event(msg.payload)

    async def _on_control(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, TeachControl)
        a = msg.payload.action
        if a == TeachControlAction.start:
            await self.start(msg.payload.bundle_id)
        elif a == TeachControlAction.stop:
            await self.stop()
        else:
            await self.cancel()

    async def start(self, bundle_id: str | None = None) -> bool:
        if self.busy:
            await self.say("I'm already learning a task. Say 'done' when you've finished showing me.")
            return False
        session = TeachSession(self.server)
        self.session = session  # before the reply: the first events may follow it at once
        try:
            st = await session.start(bundle_id)
        except (TeachError, NoClientError, TimeoutError) as e:
            self.session = None
            await self.say(f"I can't start teach mode: {e}")
            return False
        log.info("teach started", extra={"app": st.bundle_id, "session": session.session_id})
        await self.say(
            f"Teach mode is on for {st.app_name or st.bundle_id}. Show me the task, and hold the talk key to "
            "tell me what you're doing. Say 'done' when you've finished."
        )
        return True

    async def utterance(self, text: str, *, started_monotonic: float | None = None) -> None:
        """A push-to-talk utterance while teaching: narration, or the end of the lesson."""
        if self.session is None:
            return
        if TEACH_CANCEL.match(text):
            await self.cancel()
            return
        if TEACH_STOP.match(text):
            await self.stop()
            return
        now_ms = int(time.time() * 1000)
        start = now_ms - int((time.monotonic() - started_monotonic) * 1000) if started_monotonic else now_ms
        self.session.add_narration(text, start, now_ms)

    async def stop(self, *, title: str | None = None) -> asyncio.Task[TeachOutcome] | None:
        session, self.session = self.session, None
        if session is None:
            return None
        rec = await session.stop()
        log.info("teach stopped", extra={"events": len(rec.events), "narration": len(rec.narration)})
        self.finishing = asyncio.create_task(self._finish(rec, title))
        return self.finishing

    async def _finish(self, rec: object, title: str | None) -> TeachOutcome:
        from .recording import Recording

        assert isinstance(rec, Recording)
        try:
            out = await self.teacher.finish(rec, title=title)
        except Exception as e:
            log.exception("teach finish failed")
            out = TeachOutcome("empty", f"Something went wrong while saving the skill ({type(e).__name__}).")
        self.outcomes.append(out)
        with contextlib.suppress(Exception):
            await self.say(out.message)
        return out

    async def cancel(self) -> None:
        session, self.session = self.session, None
        if session is not None:
            await session.stop(drain_s=0)
            await self.say("Okay, I discarded that recording.")

    async def aclose(self) -> None:
        if self.session is not None:
            with contextlib.suppress(Exception):
                await self.session.stop(drain_s=0)
            self.session = None
        if self.finishing is not None and not self.finishing.done():
            self.finishing.cancel()
            with contextlib.suppress(BaseException):
                await self.finishing
