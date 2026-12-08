"""The browser tier's connection to the VoxOS Chrome (T3, PRD §4.3, ADR-0014): Playwright over CDP.

`BrowserSession.perceive` reads the active tab's DOM (collect.js) into a `perceive.result` (source `dom`);
`BrowserSession.perform` does one action on it. `perform` is only ever called by `Senses.execute` after the
app's guard admitted the action (`act.authorize`); the secure-field guard for DOM targets runs here, because
only the brain sees the DOM.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from voxos_brain.browser.dom import DomNode, DomSnapshot, element_hash, locate, snapshot, to_result
from voxos_brain.browser.profile import BrowserUnavailable, Endpoint, ensure_tab
from voxos_brain.schemas.generated.common import ActionType, ElementQuery
from voxos_brain.schemas.generated.ipc.act_execute import ActExecute
from voxos_brain.schemas.generated.ipc.act_result import ActError, ActErrorCode, ActResult
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult

log = logging.getLogger("voxos.browser")

COLLECT_JS = (Path(__file__).with_name("collect.js")).read_text()
# Settle (PRD §4.2 rule 6, DOM flavour): no DOM mutation for `quiet` ms, or `max` ms.
SETTLE_JS = """([quiet, max]) => new Promise((resolve) => {
  const t0 = performance.now(); let last = t0; let n = 0;
  const obs = new MutationObserver((m) => { n += m.length; last = performance.now(); });
  obs.observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
  const tick = () => {
    const now = performance.now();
    const done = (outcome) => {
      obs.disconnect(); resolve({outcome, waited_ms: now - t0, notifications: n});
    };
    if (now - last >= quiet) done("quiet");
    else if (now - t0 >= max) done("timeout");
    else setTimeout(tick, 25);
  };
  setTimeout(tick, Math.min(quiet, 50));
})"""
TEXT_ENTRY = {ActionType.set_value, ActionType.type_text, ActionType.key_combo, ActionType.select_option}
SNAPSHOTS_KEPT = 16
SCROLL_LINE_PX = 40
KEY_NAMES = {
    "cmd": "Meta", "command": "Meta", "shift": "Shift", "alt": "Alt", "option": "Alt", "opt": "Alt",
    "ctrl": "Control", "control": "Control", "return": "Enter", "enter": "Enter", "tab": "Tab",
    "space": "Space",
    "delete": "Backspace", "backspace": "Backspace", "forward_delete": "Delete", "escape": "Escape",
    "esc": "Escape", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "home": "Home", "end": "End", "pageup": "PageUp", "pagedown": "PageDown",
}  # fmt: skip
TRUTHY = {"1", "true", "yes", "on", "checked"}


class ActFailure(Exception):
    def __init__(self, code: ActErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def key_combo(keys: list[str]) -> str:
    """`["cmd", "a"]` → `Meta+a` (Playwright key syntax). Raises ValueError on an unknown name."""
    out: list[str] = []
    for k in keys:
        name = k.lower()
        if name in KEY_NAMES:
            out.append(KEY_NAMES[name])
        elif len(name) == 1 or (name.startswith("f") and name[1:].isdigit()):
            out.append(name.upper() if name.startswith("f") and len(name) > 1 else name)
        else:
            raise ValueError(f"unknown key {k!r}")
    if not out:
        raise ValueError("no keys")
    return "+".join(out)


class BrowserSession:
    """One CDP connection to the VoxOS Chrome. Acts on the active tab (the last one opened or used)."""

    def __init__(self, endpoint: Endpoint, *, bundle_id: str, app_name: str = "Google Chrome") -> None:
        self.endpoint = endpoint
        self.bundle_id = bundle_id
        self.app_name = app_name
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._snapshots: OrderedDict[str, DomSnapshot] = OrderedDict()

    # ---------------------------------------------------------------- connection

    async def connect(self) -> None:
        await asyncio.to_thread(ensure_tab, self.endpoint)
        self._pw = await async_playwright().start()
        try:
            self._browser = await self._pw.chromium.connect_over_cdp(self.endpoint.http, timeout=10_000)
        except PlaywrightError as e:
            await self._pw.stop()
            self._pw = None
            raise BrowserUnavailable(f"CDP connect failed: {e.message}") from e
        if not self._browser.contexts:
            await self.close()
            raise BrowserUnavailable("the VoxOS Chrome has no browser context")
        for ctx in self._browser.contexts:
            ctx.on("page", self._on_new_page)

    def _on_new_page(self, page: Page) -> None:
        # A new tab (target=_blank, window.open) becomes the active one, like for a person.
        self._page = page

    async def close(self) -> None:
        """Disconnect (Chrome keeps running)."""
        if self._browser is not None:
            with contextlib.suppress(PlaywrightError):
                await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()
        self._browser = self._pw = None

    @property
    def connected(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    def _context(self) -> BrowserContext:
        if self._browser is None or not self._browser.contexts:
            raise BrowserUnavailable("not connected to the VoxOS Chrome")
        return self._browser.contexts[0]

    async def page(self) -> Page:
        if self._page is not None and not self._page.is_closed():
            return self._page
        pages = [p for p in self._context().pages if not p.is_closed()]
        if not pages:
            self._page = await self._context().new_page()
            return self._page
        for p in reversed(pages):
            with contextlib.suppress(PlaywrightError):
                if await p.evaluate("document.visibilityState") == "visible":
                    self._page = p
                    return p
        self._page = pages[-1]
        return self._page

    async def goto(self, url: str, *, timeout_ms: float = 15_000) -> None:
        page = await self.page()
        # No bring_to_front: the DOM tier works in a background window and never steals the user's focus.
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

    # ---------------------------------------------------------------- perception

    async def _collect(self, page: Page, only_path: str | None = None) -> dict[str, Any]:
        opts: dict[str, Any] = {"only_path": only_path} if only_path else {}
        result: dict[str, Any] = await page.evaluate(COLLECT_JS, opts)
        return result

    async def settle(self, page: Page, quiet_ms: int = 150, max_ms: int = 2000) -> dict[str, Any]:
        try:
            info: dict[str, Any] = await page.evaluate(SETTLE_JS, [quiet_ms, max_ms])
            return info
        except PlaywrightError:
            # Navigation in progress: wait for the new document instead.
            with contextlib.suppress(PlaywrightError):
                await page.wait_for_load_state("domcontentloaded", timeout=max_ms)
            return {"outcome": "timeout", "waited_ms": float(max_ms), "notifications": 0}

    async def perceive(
        self,
        *,
        goal: str | None = None,
        settle: bool = False,
        include_text_bearing: bool = False,
        max_candidates: int | None = None,
        locate_queries: list[ElementQuery] | None = None,
        reveal: bool = False,
    ) -> PerceiveResult:
        """`reveal`: the caller is about to act on the first located element; if it is scrolled out of view,
        scroll it into view and read the page again, so the preview outlines what the user sees."""
        t0 = time.perf_counter()
        page = await self.page()
        settle_info = await self.settle(page) if settle else None
        raw = await self._collect_retrying(page)
        snap = snapshot(raw)
        if reveal and locate_queries:
            best, _ = locate(locate_queries[0], snap.nodes)
            if best is not None and snap.nodes[best].offscreen:
                with contextlib.suppress(PlaywrightError):
                    await page.locator(f"css={snap.nodes[best].path}").scroll_into_view_if_needed(
                        timeout=2000
                    )
                    await self.settle(page, max_ms=1000)
                    raw = await self._collect_retrying(page)
                    snap = snapshot(raw)
        self._keep(snap)
        res = to_result(
            snap,
            bundle_id=self.bundle_id,
            app_name=self.app_name,
            pid=self.endpoint.pid,
            timestamp_ms=int(time.time() * 1000),
            goal=goal,
            include_text_bearing=include_text_bearing,
            max_candidates=max_candidates,
            locate_queries=locate_queries,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            truncated=bool(raw.get("truncated")),
        )
        if settle_info is not None:
            from voxos_brain.schemas.generated.ipc.perceive_result import SettleInfo, SettleOutcome

            res.settle = SettleInfo(
                outcome=SettleOutcome(settle_info["outcome"]),
                waited_ms=float(settle_info["waited_ms"]),
                notifications=int(settle_info.get("notifications", 0)),
            )
        return res

    async def _collect_retrying(self, page: Page) -> dict[str, Any]:
        for attempt in range(3):
            try:
                return await self._collect(page)
            except PlaywrightError:
                # The document was replaced mid-read (navigation): wait for the new one and read again.
                if attempt == 2:
                    raise
                with contextlib.suppress(PlaywrightError):
                    await page.wait_for_load_state("domcontentloaded", timeout=2000)
        raise AssertionError("unreachable")

    def _keep(self, snap: DomSnapshot) -> None:
        self._snapshots[snap.state_hash] = snap
        self._snapshots.move_to_end(snap.state_hash)
        while len(self._snapshots) > SNAPSHOTS_KEPT:
            self._snapshots.popitem(last=False)

    # ---------------------------------------------------------------- acting

    async def _resolve(self, page: Page, request: ActExecute) -> DomNode | None:
        """The target, re-read now; refuses if it changed since the perception it was chosen from."""
        target = request.action.target
        if target is None:
            return None
        if target.candidate_id:
            if not request.state_hash:
                raise ActFailure(ActErrorCode.stale_state, "candidate_id needs the state_hash it came from")
            snap = self._snapshots.get(request.state_hash)
            if snap is None:
                raise ActFailure(ActErrorCode.stale_state, "unknown state; perceive again")
            node = snap.by_id.get(target.candidate_id)
            if node is None:
                raise ActFailure(ActErrorCode.not_found, f"no candidate {target.candidate_id} in that state")
            raw = await self._collect(page, node.path)
            if not raw["nodes"]:
                raise ActFailure(ActErrorCode.stale_state, "target is gone")
            now = DomNode.from_js(raw["nodes"][0])
            if element_hash(now) != element_hash(node):
                raise ActFailure(ActErrorCode.stale_state, "target changed since perception")
            return now
        if target.fingerprint is None:
            raise ActFailure(ActErrorCode.not_found, "target has neither id nor fingerprint")
        snap = snapshot(await self._collect(page))
        best, _count = locate(ElementQuery(fingerprint=target.fingerprint), snap.nodes)
        if best is None:
            raise ActFailure(ActErrorCode.not_found, "no element matches the fingerprint")
        return snap.nodes[best]

    async def perform(
        self, request: ActExecute, *, timeout_s: float, cancel: asyncio.Event | None = None
    ) -> ActResult:
        """One action on the active tab. Call only after the app admitted it (`act.authorize`)."""
        t0 = time.perf_counter()
        work = asyncio.ensure_future(self._perform(request, timeout_s))
        waiter = asyncio.ensure_future(cancel.wait()) if cancel is not None else None
        try:
            done, _ = await asyncio.wait(
                {work, *([waiter] if waiter else [])}, return_when=asyncio.FIRST_COMPLETED
            )
            if work not in done:
                work.cancel()
                with contextlib.suppress(BaseException):
                    await work
                raise ActFailure(ActErrorCode.cancelled, "stopped by the user")
            method, value = work.result()
            return ActResult(
                action_id=request.action_id,
                ok=True,
                method=method,
                value=value,
                duration_ms=(time.perf_counter() - t0) * 1000,
            )
        except ActFailure as f:
            return self._fail(request, f.code, f.message, t0)
        except PlaywrightTimeout as e:
            return self._fail(request, ActErrorCode.timeout, e.message.splitlines()[0], t0)
        except PlaywrightError as e:
            return self._fail(request, ActErrorCode.failed, e.message.splitlines()[0], t0)
        finally:
            if waiter is not None:
                waiter.cancel()

    @staticmethod
    def _fail(request: ActExecute, code: ActErrorCode, message: str, t0: float) -> ActResult:
        log.info("browser.refused", extra={"action": request.action.type.value, "code": code.value})
        return ActResult(
            action_id=request.action_id,
            ok=False,
            error=ActError(code=code, message=message),
            duration_ms=(time.perf_counter() - t0) * 1000,
        )

    async def _perform(self, request: ActExecute, timeout_s: float) -> tuple[str, str | None]:
        action = request.action
        t = action.type
        ms = max(timeout_s * 1000, 500)
        page = await self.page()
        if t == ActionType.open:
            if not action.url:
                raise ActFailure(ActErrorCode.unsupported, "the browser tier opens URLs only")
            await page.goto(action.url, wait_until="domcontentloaded", timeout=ms)
            return "dom_goto", None
        node = await self._resolve(page, request)
        # Secure fields (PRD §4.4): never type, paste or choose into a password field: the target, or (for
        # untargeted keys) whatever has focus.
        if t in TEXT_ENTRY:
            if node is not None and node.secure:
                raise ActFailure(
                    ActErrorCode.handoff_required_secure_field, "password field: the user types it"
                )
            if node is None:
                raw = await page.evaluate(
                    "() => { const a = document.activeElement; return !!(a && a.localName === 'input' && "
                    "(a.getAttribute('type') || '').toLowerCase() === 'password'); }"
                )
                if raw:
                    raise ActFailure(
                        ActErrorCode.handoff_required_secure_field,
                        "focus is in a password field: the user types it",
                    )
        loc = page.locator(f"css={node.path}") if node is not None else None
        if t == ActionType.read:
            if node is None:
                raise ActFailure(ActErrorCode.unsupported, "read needs a target in the browser tier")
            if node.secure:
                return "dom_read", None
            return "dom_read", node.value if node.value is not None else (node.title or "")
        if loc is None:
            if t == ActionType.type_text:
                await page.keyboard.insert_text(action.value or "")
                return "dom_insert_text", None
            if t == ActionType.key_combo:
                await page.keyboard.press(self._combo(action.keys))
                return "dom_key", None
            if t == ActionType.scroll:
                dx, dy = _scroll_delta(action.direction.value if action.direction else "down", action.amount)
                await page.mouse.wheel(dx, dy)
                return "dom_wheel", None
            raise ActFailure(ActErrorCode.not_found, f"{t.value} needs a target")
        assert node is not None
        if t == ActionType.click:
            await loc.click(timeout=ms)
            return "dom_click", None
        if t == ActionType.double_click:
            await loc.dblclick(timeout=ms)
            return "dom_dblclick", None
        if t == ActionType.right_click:
            await loc.click(button="right", timeout=ms)
            return "dom_right_click", None
        if t == ActionType.focus:
            await loc.focus(timeout=ms)
            return "dom_focus", None
        if t == ActionType.scroll:
            await loc.scroll_into_view_if_needed(timeout=ms)
            if action.direction is not None:
                dx, dy = _scroll_delta(action.direction.value, action.amount)
                await loc.hover(timeout=ms)
                await page.mouse.wheel(dx, dy)
            return "dom_scroll", None
        if t == ActionType.key_combo:
            await loc.press(self._combo(action.keys), timeout=ms)
            return "dom_key", None
        if t == ActionType.type_text:
            await loc.focus(timeout=ms)
            await page.keyboard.insert_text(action.value or "")
            return "dom_insert_text", None
        value = action.value or ""
        if t == ActionType.set_value:
            if node.role in ("AXCheckBox", "AXRadioButton"):
                await loc.set_checked(value.lower() in TRUTHY, timeout=ms)
                return "dom_set_checked", None
            if node.tag == "select":
                return await self._select(loc, value, ms), None
            await loc.fill(value, timeout=ms)
            return "dom_fill", None
        if t == ActionType.select_option:
            if node.tag == "select":
                return await self._select(loc, value, ms), None
            # A custom picker (segmented control, listbox, menu): click its option with that exact text.
            option = loc.get_by_text(value, exact=True)
            if await option.count() == 0:
                if (node.title or "") == value:
                    await loc.click(timeout=ms)
                    return "dom_click_option", None
                raise ActFailure(ActErrorCode.not_found, f"no option {value!r}")
            await option.first.click(timeout=ms)
            return "dom_click_option", None
        raise ActFailure(ActErrorCode.unsupported, f"{t.value} is not a browser-tier action")

    @staticmethod
    async def _select(loc: Any, value: str, ms: float) -> str:
        try:
            await loc.select_option(label=value, timeout=ms)
        except PlaywrightError:
            await loc.select_option(value=value, timeout=ms)
        return "dom_select"

    @staticmethod
    def _combo(keys: list[str] | None) -> str:
        try:
            return key_combo(keys or [])
        except ValueError as e:
            raise ActFailure(ActErrorCode.failed, str(e)) from e


def _scroll_delta(direction: str, amount: float | None) -> tuple[float, float]:
    px = max(1.0, amount or 3) * SCROLL_LINE_PX
    return {
        "down": (0.0, px),
        "up": (0.0, -px),
        "right": (px, 0.0),
        "left": (-px, 0.0),
    }[direction]
