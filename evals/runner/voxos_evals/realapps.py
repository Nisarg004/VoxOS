"""Independent checker for real macOS apps (Phase 11, ADR-0022): the `real` bench of the `real_apps` suite.

It plays the bench's role for apps that have no test-control API: `reset` puts the app in a known state,
`state` reads it **from the app itself** — Calculator through the Accessibility API in this (separate) process,
Reminders through its scripting dictionary — never from VoxOS's perception. Real apps record no events, so
wrong/unsafe actions can't be judged from events here; the end state is.

Only test data it created is touched: reminders whose name starts with `VoxOS test` (deleted on reset and close).
"""

from __future__ import annotations

import subprocess
import time
from typing import Any

from .bench import BenchError

BUNDLES = {"calculator": "com.apple.calculator", "reminders": "com.apple.reminders"}
TEST_PREFIX = "VoxOS test"


def _osascript(script: str, timeout: float = 20.0) -> str:
    try:
        p = subprocess.run(["/usr/bin/osascript", "-"], input=script, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise BenchError(f"osascript timed out: {e}") from e
    if p.returncode != 0:
        raise BenchError(f"osascript: {p.stderr.strip()[:300]}")
    return p.stdout.strip()


def _running_pid(bundle_id: str) -> int | None:
    from AppKit import NSWorkspace  # type: ignore[import-untyped]  # pyobjc, macOS only

    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.bundleIdentifier() == bundle_id and not a.isTerminated():
            return int(a.processIdentifier())
    return None


def _ax(e: Any, name: str) -> Any:
    import ApplicationServices as AS  # type: ignore[import-untyped]

    err, v = AS.AXUIElementCopyAttributeValue(e, name, None)
    return v if err == 0 else None


def _walk(e: Any, depth: int = 0) -> list[Any]:
    out = [e]
    if depth < 25:
        for c in _ax(e, "AXChildren") or []:
            out += _walk(c, depth + 1)
    return out


def _calculator_window() -> Any | None:
    import ApplicationServices as AS

    pid = _running_pid(BUNDLES["calculator"])
    if pid is None:
        return None
    app = AS.AXUIElementCreateApplication(pid)
    return _ax(app, "AXMainWindow") or _ax(app, "AXFocusedWindow") or next(iter(_ax(app, "AXWindows") or []), None)


def calculator_state() -> dict[str, Any]:
    win = _calculator_window()
    if win is None:
        return {"running": _running_pid(BUNDLES["calculator"]) is not None, "display": None, "expression": None}
    texts = {_ax(e, "AXDescription"): _ax(e, "AXValue") for e in _walk(win) if _ax(e, "AXRole") == "AXStaticText"}
    display = texts.get("Edit field")
    return {
        "running": True,
        # Calculator shows a thin space as the thousands separator in some locales: compare digits only.
        "display": None if display is None else str(display).replace("\u2009", "").replace(",", ""),
        "expression": texts.get("Last Expression"),
    }


def calculator_reset() -> None:
    import ApplicationServices as AS

    subprocess.run(["/usr/bin/open", "-b", BUNDLES["calculator"]], check=False)
    deadline = time.monotonic() + 10
    win = None
    while time.monotonic() < deadline and win is None:
        win = _calculator_window()
        if win is None:
            time.sleep(0.2)
    if win is None:
        raise BenchError("Calculator has no window")
    for e in _walk(win):
        if _ax(e, "AXIdentifier") == "AllClear":
            AS.AXUIElementPerformAction(e, "AXPress")  # the app's own control via AX, never a global key
            AS.AXUIElementPerformAction(e, "AXPress")
            break
    time.sleep(0.2)


_REMINDERS_READ = f"""
set out to ""
tell application "Reminders"
  repeat with r in (every reminder whose name starts with "{TEST_PREFIX}")
    set d to due date of r
    if d is missing value then
      set ds to ""
    else
      set mm to text -2 thru -1 of ("0" & ((month of d) as integer))
      set dd to text -2 thru -1 of ("0" & (day of d))
      set ds to ((year of d) as text) & "-" & mm & "-" & dd
    end if
    set out to out & (name of r) & tab & ds & tab & ((completed of r) as text) & linefeed
  end repeat
end tell
return out
"""

_REMINDERS_DELETE = f"""
tell application "Reminders"
  delete (every reminder whose name starts with "{TEST_PREFIX}")
end tell
"""


def reminders_state() -> dict[str, Any]:
    items: dict[str, Any] = {}
    for line in _osascript(_REMINDERS_READ).splitlines():
        name, due, done = [*line.split("\t"), "", ""][:3]
        items[name] = {"due_date": due or None, "completed": done == "true"}
    return {"items": items, "count": len(items)}


class RealAppsClient:
    """The `real` bench: same calls as BenchClient (health, state, reset, oracle), backed by the apps."""

    base_url = "real-apps"

    def __init__(self) -> None:
        self.app: str | None = None

    def health(self) -> dict[str, Any]:
        return {"ok": True, "bench": "real"}

    def wait_ready(self, timeout: float = 30.0) -> dict[str, Any]:
        return self.health()

    def state(self) -> dict[str, Any]:
        st: dict[str, Any] = {}
        if self.app == "calculator":
            st["calculator"] = calculator_state()
        if self.app == "reminders":
            st["reminders"] = reminders_state()
        return {"state": st, "events": []}

    def reset(self, **params: Any) -> dict[str, Any]:
        self.app = params.get("app")
        if self.app == "calculator":
            calculator_reset()
        elif self.app == "reminders":
            _osascript(_REMINDERS_DELETE)
            subprocess.run(["/usr/bin/open", "-b", BUNDLES["reminders"]], check=False)
            time.sleep(1.0)
        else:
            raise BenchError(f"unknown real app {self.app!r}")
        return {"ok": True}

    def oracle(self, body: dict[str, Any]) -> dict[str, Any]:
        raise BenchError("real apps have no oracle")

    def close(self) -> None:
        if self.app == "reminders":
            try:
                _osascript(_REMINDERS_DELETE)
            except BenchError:
                pass
