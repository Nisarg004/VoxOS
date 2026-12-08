"""The simulated user who teaches (teach executor, ADR-0016 §8).

It finds elements the way a person looks at the screen, through VoxOS perception (read only), and then acts
like a person: plain HID mouse and keyboard events posted from this process. They are not tagged as VoxOS's
own, so the app's teach recorder sees them exactly as it sees the user's input. Hands off the Mac meanwhile:
real input would be recorded too.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import Quartz  # type: ignore[import-untyped]
from voxos_brain.brain.senses import Senses
from voxos_brain.schemas.generated.common import ElementQuery, Fingerprint, Rect

from .models import DemoStep

# KeyMap names (apps/mac VoxHands/KeyMap.swift) → virtual key codes, for the keys demos use.
KEY_CODES = {
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53, "esc": 53,
    "left": 123, "right": 124, "down": 125, "up": 126, "a": 0, "s": 1, "f": 3, "n": 45, "v": 9, "z": 6,
}  # fmt: skip
FLAGS = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "shift": Quartz.kCGEventFlagMaskShift,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "ctrl": Quartz.kCGEventFlagMaskControl,
}
PAUSE_S = 0.6  # between actions: about human pace, and enough for the recorder's settled read


class DemoError(Exception):
    pass


def _post(e: object) -> None:
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)


_key_pid: int | None = None


def _post_key(e: object) -> None:
    """Keystrokes go to the app being taught (its frontmost window has the focus the click gave it). Posted at
    the HID tap from this process they never reached the bench (measured S13); to the app's pid they do."""
    if _key_pid is not None:
        Quartz.CGEventPostToPid(_key_pid, e)
    else:
        _post(e)


def _mouse(kind: int, x: float, y: float, button: int, clicks: int = 1) -> None:
    e = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button)
    Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, clicks)
    _post(e)


def click(x: float, y: float, *, count: int = 1, right: bool = False) -> None:
    _mouse(Quartz.kCGEventMouseMoved, x, y, Quartz.kCGMouseButtonLeft)
    time.sleep(0.05)
    down, up, button = (
        (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)
        if right
        else (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft)
    )
    for n in range(1, count + 1):
        _mouse(down, x, y, button, n)
        time.sleep(0.03)
        _mouse(up, x, y, button, n)
        time.sleep(0.08)


def type_text(text: str) -> None:
    for ch in text:
        for down in (True, False):
            e = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(e, len(ch.encode("utf-16-le")) // 2, ch)
            _post_key(e)
        time.sleep(0.04)


def key(names: list[str]) -> None:
    mods = [n for n in names if n in FLAGS]
    keys = [n for n in names if n not in FLAGS]
    if len(keys) != 1 or keys[0] not in KEY_CODES:
        raise DemoError(f"demo can't press {names}")
    flags = 0
    for m in mods:
        flags |= FLAGS[m]
    for down in (True, False):
        e = Quartz.CGEventCreateKeyboardEvent(None, KEY_CODES[keys[0]], down)
        Quartz.CGEventSetFlags(e, flags)
        _post_key(e)
        time.sleep(0.03)


def center(r: Rect) -> tuple[float, float]:
    return r.x + r.w / 2, r.y + r.h / 2


class Demonstrator:
    def __init__(self, senses: Senses, bundle_id: str, narrate: Callable[[str], None]) -> None:
        global _key_pid
        from AppKit import NSWorkspace  # type: ignore[import-untyped]

        apps = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.bundleIdentifier() == bundle_id]
        _key_pid = int(apps[0].processIdentifier()) if apps else None
        self.senses = senses
        self.bundle_id = bundle_id
        self.narrate = narrate

    async def frame(self, q: ElementQuery, timeout_s: float = 4.0) -> Rect:
        deadline = time.monotonic() + timeout_s
        while True:
            r = await self.senses.perceive(bundle_id=self.bundle_id, settle=True, locate=[q])
            cid = r.located[0].candidate_id if r.located else None
            if cid is not None:
                return next(c for c in r.candidates if c.id == cid).frame
            if time.monotonic() > deadline:
                raise DemoError(f"demo can't see {q.model_dump(exclude_none=True)}")
            await asyncio.sleep(0.2)

    async def by_id(self, ident: str) -> Rect:
        return await self.frame(ElementQuery(fingerprint=Fingerprint(identifier=ident)))

    async def do(self, s: DemoStep) -> None:
        if s.do == "narrate":
            assert s.text is not None
            self.narrate(s.text)
            return
        if s.do == "key":
            assert s.keys is not None
            key(s.keys)
        elif s.do in ("click", "double_click", "right_click"):
            assert s.id is not None
            x, y = center(await self.by_id(s.id))
            click(x, y, count=2 if s.do == "double_click" else 1, right=s.do == "right_click")
        elif s.do == "type":
            assert s.id is not None and s.value is not None
            x, y = center(await self.by_id(s.id))
            click(x, y)
            await asyncio.sleep(0.3)
            key(["cmd", "a"])  # replace what is there, as a person would
            type_text(s.value)
        elif s.do == "select":
            assert s.id is not None and s.value is not None
            x, y = center(await self.by_id(s.id))
            click(x, y)
            await asyncio.sleep(0.5)
            item = await self.frame(ElementQuery(role="AXMenuItem", title=s.value))
            ix, iy = center(item)
            click(ix, iy)
        await asyncio.sleep(PAUSE_S)
