"""Web cases (bench-web) through the browser tier (T3, ADR-0014): the VoxOS Chrome shows the bench page, and
the brain's `Senses` read its DOM and act over CDP after the app's guard admits each action.

The page is loaded fresh for every case (after the bench reset), and the case starts only once the page has
rendered the reset's generation, so no case sees the previous case's screen.
"""

from __future__ import annotations

from voxos_brain.brain.senses import Senses
from voxos_brain.browser import BrowserSession, open_browser
from voxos_brain.config import Config
from voxos_brain.ipc.server import BrainServer

from ..bench import BenchClient

READY_JS = "g => document.body.dataset.benchReady === '1' && document.body.dataset.benchGeneration === String(g)"


class WebTier:
    def __init__(self) -> None:
        self.session: BrowserSession | None = None

    async def senses(self, server: BrainServer, cfg: Config) -> Senses:
        if self.session is None or not self.session.connected:
            self.session = await open_browser(cfg.browser, start=True)
            if self.session is None:
                raise RuntimeError("the browser tier is off ([browser] enabled = false)")
        return Senses(server, self.session)

    async def show(self, bench: BenchClient) -> None:
        """Load the bench page and wait until it shows the state the reset produced."""
        assert self.session is not None
        generation = bench.health().get("generation")
        await self.session.goto(bench.base_url + "/")
        page = await self.session.page()
        await page.wait_for_function(READY_JS, arg=generation, timeout=15_000)

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
            self.session = None
