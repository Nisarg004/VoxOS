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

BUNDLES = {
    "calculator": "com.apple.calculator",
    "reminders": "com.apple.reminders",
    "finder": "com.apple.finder",
    "notes": "com.apple.Notes",
    "system": "",
    "safari": "com.apple.Safari",
    "chrome": "com.google.Chrome",
    "textedit": "com.apple.TextEdit",
    "preview": "com.apple.Preview",
}
# AppleScript application names and what a blank new tab's URL looks like, per browser.
BROWSERS = {
    "safari": ("Safari", ("favorites://", "", "missing value", "about:blank")),
    "chrome": ("Google Chrome", ("chrome://newtab/", "about:blank", "")),
}
TEST_PREFIX = "VoxOS test"


def _osascript(script: str, timeout: float = 20.0) -> str:
    try:
        p = subprocess.run(["/usr/bin/osascript", "-"], input=script, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise BenchError(f"osascript timed out: {e}") from e
    if p.returncode != 0:
        raise BenchError(f"osascript: {p.stderr.strip()[:300]}")
    return p.stdout.strip()


def _pump() -> None:
    """NSWorkspace updates its list of running apps on the run loop: a script must spin it to see launches/quits."""
    from Foundation import NSDate, NSRunLoop  # type: ignore[import-untyped]

    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))


def _running_pid(bundle_id: str) -> int | None:
    from AppKit import NSWorkspace  # type: ignore[import-untyped]  # pyobjc, macOS only

    _pump()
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


def _frontmost_bundle() -> str | None:
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return str(app.bundleIdentifier()) if app is not None else None


def _windows(bundle: str) -> list[Any]:
    import ApplicationServices as AS

    pid = _running_pid(bundle)
    if pid is None:
        return []
    return list(_ax(AS.AXUIElementCreateApplication(pid), "AXWindows") or [])


def _is_hidden(bundle: str) -> bool:
    from AppKit import NSRunningApplication

    _pump()
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
    return bool(apps) and all(bool(a.isHidden()) for a in apps)


def system_volume() -> dict[str, Any]:
    """Output volume and mute from the system (AppleScript's volume settings; a separate process)."""
    script = 'set v to get volume settings\nreturn (output volume of v as text) & "," & (output muted of v as text)'
    vol, muted = [*_osascript(script).split(","), "", ""][:2]
    return {"volume": int(vol) if vol.strip().isdigit() else None, "muted": muted.strip() == "true"}


def set_system_volume(level: int, muted: bool = False) -> None:
    _osascript(f"set volume output volume {int(level)}\nset volume output muted {'true' if muted else 'false'}")


def stop_voxos_chrome() -> int:
    """Stops VoxOS's own automation Chrome (debugging port + a VoxOS profile folder): with two Chromes running,
    AppleScript addresses one of them unpredictably (S22), so browser cases run against the user's Chrome alone.
    The user's own Chrome is never touched."""
    import os
    import signal

    out = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    stopped = 0
    for line in out.splitlines():
        pid_s, _, cmd = line.strip().partition(" ")
        if "/MacOS/Google Chrome" not in cmd or "--remote-debugging-port" not in cmd:
            continue
        if "/VoxOS/" in cmd or "eval-home" in cmd:
            try:
                os.kill(int(pid_s), signal.SIGTERM)
                stopped += 1
            except (ProcessLookupError, ValueError, PermissionError):
                pass
    if stopped:
        time.sleep(1.5)
    return stopped


def browser_state(key: str) -> dict[str, Any]:
    name, _ = BROWSERS[key]
    out = _osascript(
        f'tell application "{name}"\nif (count windows) = 0 then return "0,0"\n'
        f'return ((count windows) as text) & "," & ((count tabs of front window) as text)\nend tell'
    )
    windows, tabs = [*out.split(","), "0", "0"][:2]
    return {**app_state(BUNDLES[key]), "browser_windows": int(windows or 0), "tabs": int(tabs or 0)}


def _last_tab_url(key: str) -> str:
    name, _ = BROWSERS[key]
    prop = "URL of last tab of front window"
    return _osascript(f'tell application "{name}" to return ({prop}) as text').strip()


def close_new_tabs(key: str, baseline: int) -> int:
    """Closes blank tabs, wherever they are (Safari opens a new tab next to the current one), until the front
    window is back to its tab count from before the case. Only blank tabs: they hold nothing to lose."""
    name, blank = BROWSERS[key]
    tests = " or ".join(["u is missing value", *(f'u is "{b}"' for b in blank if b)])
    script = (
        f'tell application "{name}"\nset n to count tabs of front window\n'
        f"repeat with i from n to 1 by -1\nset u to URL of tab i of front window\n"
        f'if {tests} or u starts with "favorites://" then\nclose tab i of front window\nreturn "closed"\n'
        'end if\nend repeat\nreturn "none"\nend tell'
    )
    closed = 0
    for _ in range(10):
        if browser_state(key)["tabs"] <= baseline or _osascript(script) != "closed":
            break
        closed += 1
    return closed


def app_state(bundle: str) -> dict[str, Any]:
    """Process and window state of any app, read from the system (never from VoxOS)."""
    windows = _windows(bundle)
    visible = [w for w in windows if not _ax(w, "AXMinimized")]
    return {
        "hidden": _is_hidden(bundle),
        "running": _running_pid(bundle) is not None,
        "frontmost": _frontmost_bundle() == bundle,
        "windows": len(windows),
        "visible_windows": len(visible),
        "minimized": any(bool(_ax(w, "AXMinimized")) for w in windows),
    }


def app_reset(bundle: str, state: str) -> None:
    """quit: not running | window: running with a window, in front | no_window: running, every window closed."""
    import ApplicationServices as AS

    if state == "quit":
        _quit(bundle)
        return
    subprocess.run(["/usr/bin/open", "-b", bundle], check=False)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not _windows(bundle):
        time.sleep(0.2)
    if not _windows(bundle):
        raise BenchError(f"{bundle} has no window")
    if state == "no_window":
        for w in _windows(bundle):
            close = _ax(w, "AXCloseButton")
            if close is not None:
                AS.AXUIElementPerformAction(close, "AXPress")
        time.sleep(0.5)
        if _running_pid(bundle) is None or _windows(bundle):
            raise BenchError(f"{bundle}: could not set up 'running with no window'")


def calculator_state() -> dict[str, Any]:
    base = app_state(BUNDLES["calculator"])
    win = _calculator_window()
    if win is None:
        return {**base, "display": None, "expression": None}
    texts = {_ax(e, "AXDescription"): _ax(e, "AXValue") for e in _walk(win) if _ax(e, "AXRole") == "AXStaticText"}
    display = texts.get("Edit field")
    return {
        **base,
        # Calculator shows a thin space as the thousands separator in some locales: compare digits only.
        "display": None if display is None else str(display).replace("\u2009", "").replace(",", ""),
        "expression": texts.get("Last Expression"),
    }


def _quit(bundle: str) -> None:
    from AppKit import NSRunningApplication

    for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
        a.terminate()
    deadline = time.monotonic() + 10
    while _running_pid(bundle) is not None and time.monotonic() < deadline:
        time.sleep(0.2)
    if _running_pid(bundle) is not None:
        raise BenchError(f"{bundle} did not quit")


def calculator_reset(state: str = "window") -> None:
    """window: running, one cleared window (default) | quit: not running | no_window: running, window closed."""
    import ApplicationServices as AS

    if state == "quit":
        _quit(BUNDLES["calculator"])
        return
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
    if state == "no_window":
        raise BenchError("Calculator quits when its window closes: use Notes for 'no_window'")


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
        self.start: str | None = None
        self._volume0: dict[str, Any] | None = None
        self._browser: tuple[str, int] | None = None  # (browser, tab count before the case)
        self._browser_windows = 0
        self._first_tabs: dict[str, int] = {}  # each browser's tab count before its first case

    def _cleanup_browser(self) -> None:
        if self._browser is not None:
            key, baseline = self._browser
            try:
                close_new_tabs(key, baseline)
            except BenchError:
                pass
            self._browser = None

    def health(self) -> dict[str, Any]:
        return {"ok": True, "bench": "real"}

    def wait_ready(self, timeout: float = 30.0) -> dict[str, Any]:
        return self.health()

    def state(self) -> dict[str, Any]:
        st: dict[str, Any] = {}
        if self.app == "calculator":
            st["calculator"] = calculator_state()
        if "notes" in (self.app, self.start):
            st["notes"] = app_state(BUNDLES["notes"])
        if "calculator" in (self.app, self.start) and "calculator" not in st:
            st["calculator"] = calculator_state()
        if self.app == "system":
            st["system"] = system_volume()
        for key in BROWSERS:
            if key in (self.app, self.start):
                st[key] = browser_state(key)
                if self._browser is not None and self._browser[0] == key:
                    st[key]["tabs_added"] = st[key]["tabs"] - self._browser[1]
                    st[key]["windows_added"] = st[key]["browser_windows"] - self._browser_windows
        if self.app == "reminders":
            st["reminders"] = reminders_state()
        return {"state": st, "events": []}

    def reset(self, **params: Any) -> dict[str, Any]:
        out = self._reset_app(**params)
        start, start_state = params.get("start_in"), params.get("start_state")
        if start and start_state:  # the app in front when the command is given (set up last)
            if start not in BUNDLES:
                raise BenchError(f"unknown start app {start!r}")
            app_reset(BUNDLES[start], start_state)
        self.start = start
        return out

    def _reset_app(self, **params: Any) -> dict[str, Any]:
        self.app = params.get("app")
        if self.app == "calculator":
            calculator_reset(params.get("app_state") or "window")
        elif self.app == "notes":
            app_reset(BUNDLES["notes"], params.get("app_state") or "window")
        elif self.app in BROWSERS:
            self._cleanup_browser()
            if self.app == "chrome":
                stop_voxos_chrome()
            app_reset(BUNDLES[self.app], "window")
            name, _ = BROWSERS[self.app]
            deadline = time.monotonic() + 10
            while browser_state(self.app)["browser_windows"] == 0 and time.monotonic() < deadline:
                time.sleep(0.3)
            if browser_state(self.app)["browser_windows"] == 0:
                _osascript(f'tell application "{name}" to make new window')
                time.sleep(0.5)
            b = browser_state(self.app)
            self._browser = (self.app, b["tabs"])
            self._first_tabs.setdefault(self.app, b["tabs"])
            self._browser_windows = b["browser_windows"]
        elif self.app == "system":
            if self._volume0 is None:
                self._volume0 = system_volume()  # restored on close
            set_system_volume(int(params.get("app_state_level") or 30))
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
        self._cleanup_browser()
        # Backstop (S22: 6 blank Chrome tabs were left once, cause not found): back to the count before the
        # first case, closing blank tabs only.
        for key, first in self._first_tabs.items():
            try:
                close_new_tabs(key, first)
            except BenchError:
                pass
        if self._volume0 is not None and self._volume0.get("volume") is not None:
            try:
                set_system_volume(int(self._volume0["volume"]), bool(self._volume0.get("muted")))
            except BenchError:
                pass
        if self.app == "reminders":
            try:
                _osascript(_REMINDERS_DELETE)
            except BenchError:
                pass
