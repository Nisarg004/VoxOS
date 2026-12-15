"""Shadow work off the critical path (ADR-0022): logged-only model calls run as background tasks.

A shadow answer is never acted on, so nothing has to wait for it. `Background.spawn` keeps a reference
until the task ends (asyncio only keeps weak ones) and logs failures; `drain()` waits for what is still
running (end of a task session, tests).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

log = logging.getLogger(__name__)


class Background:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any], what: str) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)

        def done(t: asyncio.Task[Any]) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                log.warning("background %s failed", what, extra={"error": type(t.exception()).__name__})

        task.add_done_callback(done)

    @property
    def pending(self) -> int:
        return len(self._tasks)

    def cancel_all(self) -> int:
        """Cancels what is still running (a spoken reply the user has moved on from). Returns how many."""
        n = 0
        for t in list(self._tasks):
            if not t.done():
                t.cancel()
                n += 1
        return n

    async def drain(self, timeout: float = 10.0) -> None:
        if not self._tasks:
            return
        _, still = await asyncio.wait(set(self._tasks), timeout=timeout)
        for t in still:
            t.cancel()
