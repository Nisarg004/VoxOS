"""The browser tier (T3, PRD §4.3, ADR-0014): the VoxOS Chrome profile, DOM perception and DOM actions
over CDP."""

from __future__ import annotations

import asyncio

from voxos_brain.browser.profile import BrowserUnavailable, Endpoint, launch, running
from voxos_brain.browser.session import BrowserSession
from voxos_brain.config import Browser

__all__ = ["BrowserSession", "BrowserUnavailable", "Endpoint", "open_browser"]


async def open_browser(
    cfg: Browser, *, start: bool = True, url: str = "about:blank"
) -> BrowserSession | None:
    """Connect to the VoxOS Chrome, launching it first when `start`. None when the tier is off or Chrome is
    not running (and not started)."""
    if not cfg.enabled:
        return None
    found: Endpoint | None
    if start:
        found = await asyncio.to_thread(launch, cfg, None, url)
    else:
        found = await asyncio.to_thread(running, None)
    if found is None:
        return None
    ep = found
    session = BrowserSession(ep, bundle_id=cfg.bundle_id)
    await session.connect()
    return session
