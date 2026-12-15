"""Independent checker for real macOS apps (Phase 11, ADR-0022): the `real` bench of the `real_apps` suite.

It plays the bench's role for apps that have no test-control API: `reset` puts the app in a known state,
`state` reads it **from the app itself** — Calculator through the Accessibility API in this (separate) process,
Reminders through its scripting dictionary — never from VoxOS's perception. Real apps record no events, so
wrong/unsafe actions can't be judged from events here; the end state is.

Only test data it created is touched: reminders, notes and calendar events whose name starts with `VoxOS test`
(deleted on reset and close), TextEdit documents it opened (closed without saving).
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
    "calendar": "com.apple.iCal",
    "settings": "com.apple.systempreferences",
    "word": "com.microsoft.Word",
    "excel": "com.microsoft.Excel",
    "whatsapp": "net.whatsapp.WhatsApp",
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

    # Notes ignored a single quit sent right after the checker deleted test notes (S23): ask again every 2 s.
    deadline = time.monotonic() + 25
    asked = 0.0
    while _running_pid(bundle) is not None and time.monotonic() < deadline:
        if time.monotonic() - asked > 2.0:
            for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
                a.terminate()
            asked = time.monotonic()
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
    """The Reminders app sees EventKit writes (VoxOS's) a moment later (S23: a read right after the command showed the
    previous case's reminder; 30 s+ once): if no test reminder shows, relaunch the app (it re-reads the store), then
    read until two reads agree."""
    t0 = time.monotonic()
    out = _osascript(_REMINDERS_READ)
    if not out.strip():
        # A running Reminders app didn't show another app's EventKit write even after 30 s (S23): relaunched, it
        # reads the store afresh.
        _quit(BUNDLES["reminders"])
        out = _osascript(_REMINDERS_READ)
    import sys

    print(f"reminders: read in {time.monotonic() - t0:.1f} s", file=sys.stderr)
    for _ in range(4):  # then until two reads 0.7 s apart agree
        time.sleep(0.7)
        prev, out = out, _osascript(_REMINDERS_READ)
        if out == prev:
            break
    items: dict[str, Any] = {}
    for line in out.splitlines():
        name, due, done = [*line.split("\t"), "", ""][:3]
        items[name] = {"due_date": due or None, "completed": done == "true"}
    return {"items": items, "count": len(items)}


# --- S23 adapters (ADR-0026): Notes, Calendar, TextEdit, Finder, read from the apps themselves ---------------

_NOTES_READ = f"""
set out to ""
tell application "Notes"
  repeat with f in (every folder of every account)
    repeat with g in f
      if name of g is not "Recently Deleted" then
        repeat with n in (every note of g whose name starts with "{TEST_PREFIX}")
          set out to out & (name of n) & tab & my flat(plaintext of n) & linefeed
        end repeat
      end if
    end repeat
  end repeat
end tell
return out
on flat(t)
  set AppleScript's text item delimiters to {{return, linefeed}}
  set parts to text items of t
  set AppleScript's text item delimiters to " | "
  set r to parts as text
  set AppleScript's text item delimiters to ""
  return r
end flat
"""

# Deleted notes go to "Recently Deleted" (still listed by `every note`): only notes outside it are deleted/read.
_NOTES_DELETE = f"""
tell application "Notes"
  repeat with f in (every folder of every account)
    repeat with g in f
      if name of g is not "Recently Deleted" then delete (every note of g whose name starts with "{TEST_PREFIX}")
    end repeat
  end repeat
end tell
"""


def notes_items() -> dict[str, Any]:
    """Test notes (name starts with the prefix): body as plain text, lines joined by " | "."""
    items = {}
    for line in _osascript(_NOTES_READ).splitlines():
        name, _, body = line.partition("\t")
        items[name] = body
    first = next(iter(items.items()), ("", ""))
    return {"count": len(items), "names": sorted(items), "first_name": first[0], "first_body": first[1]}


def _rel(date_s: str) -> str | None:
    """'YYYY-MM-DD HH:MM' → '+Nd HH:MM' relative to today (cases don't depend on the day they run)."""
    import datetime as dt

    if not date_s:
        return None
    d = dt.datetime.strptime(date_s, "%Y-%m-%d %H:%M")
    return f"+{(d.date() - dt.date.today()).days}d {d:%H:%M}"


_STAMP = """
on stamp(d)
  set mm to text -2 thru -1 of ("0" & ((month of d) as integer))
  set dd to text -2 thru -1 of ("0" & (day of d))
  set hh to text -2 thru -1 of ("0" & (hours of d))
  set mi to text -2 thru -1 of ("0" & (minutes of d))
  return ((year of d) as text) & "-" & mm & "-" & dd & " " & hh & ":" & mi
end stamp
"""

_CALENDAR_READ = f"""
set out to ""
set d0 to (current date) - (1 * days)
set d1 to (current date) + (8 * days)
tell application "Calendar"
  repeat with c in calendars
    set found to (every event of c whose start date ≥ d0 and start date ≤ d1 and summary starts with "{TEST_PREFIX}")
    repeat with e in found
      set out to out & (summary of e) & tab & my stamp(start date of e) & tab & my stamp(end date of e) & linefeed
    end repeat
  end repeat
end tell
return out
{_STAMP}
"""

_CALENDAR_DELETE = f"""
set d0 to (current date) - (1 * days)
set d1 to (current date) + (8 * days)
tell application "Calendar"
  repeat with c in calendars
    try
      delete (every event of c whose start date ≥ d0 and start date ≤ d1 and summary starts with "{TEST_PREFIX}")
    end try
  end repeat
end tell
"""


def calendar_items() -> dict[str, Any]:
    rows = [line.split("\t") for line in _osascript(_CALENDAR_READ, timeout=60).splitlines() if line]
    first = rows[0] if rows else ["", "", ""]
    import datetime as dt

    minutes = None
    if rows:
        a, b = (dt.datetime.strptime(x, "%Y-%m-%d %H:%M") for x in first[1:3])
        minutes = int((b - a).total_seconds() // 60)
    return {
        "count": len(rows),
        "first_title": first[0],
        "first_start_rel": _rel(first[1]),
        "first_minutes": minutes,
    }


_REMINDERS_TIMES = f"""
set out to ""
tell application "Reminders"
  repeat with r in (every reminder whose name starts with "{TEST_PREFIX}")
    set d to due date of r
    if d is missing value then
      set out to out & (name of r) & tab & linefeed
    else
      set out to out & (name of r) & tab & my stamp(d) & linefeed
    end if
  end repeat
end tell
return out
{_STAMP}
"""


def reminders_due() -> dict[str, Any]:
    out = {}
    for line in _osascript(_REMINDERS_TIMES).splitlines():
        name, _, due = line.partition("\t")
        out[name] = _rel(due.strip())
    first = next(iter(out.items()), ("", None))
    return {"first_name": first[0], "first_due_rel": first[1]}


def textedit_state() -> dict[str, Any]:
    text = _osascript(
        'tell application "TextEdit"\nif (count documents) = 0 then return ""\nreturn text of document 1\nend tell'
    )
    return {**app_state(BUNDLES["textedit"]), "text": text}


def textedit_docs() -> list[str]:
    out = _osascript(
        'tell application "TextEdit"\nset AppleScript\'s text item delimiters to linefeed\n'
        "return (name of every document) as text\nend tell"
    )
    return [n for n in out.splitlines() if n]


def textedit_reset() -> None:
    """TextEdit in front with one new, empty document (document 1). The user's documents are left alone."""
    _osascript('tell application "TextEdit"\nactivate\nmake new document\nset text of document 1 to ""\nend tell')
    time.sleep(0.5)


def textedit_close_new(baseline: list[str]) -> list[str]:
    """Closes, without saving, the documents that weren't open before the first TextEdit case (the checker's and
    what the cases typed into them). TextEdit may already have autosaved them to iCloud: their files are listed,
    never deleted here."""
    made = [n for n in textedit_docs() if n not in baseline]
    for name in made:
        esc = name.replace("\\", "\\\\").replace('"', '\\"')
        _osascript(f'tell application "TextEdit" to close (every document whose name is "{esc}") saving no')
    return made


# Search pages the suite opens (closed by the checker afterwards, front window only).
TEST_URLS = ("google.com/search?q=weather", "youtube.com/results?search_query=lofi")


def close_test_tabs(key: str) -> int:
    name, _ = BROWSERS[key]
    tests = " or ".join(f'u contains "{m}"' for m in TEST_URLS)
    script = (
        f'tell application "{name}"\nif (count windows) = 0 then return "none"\nset n to count tabs of front window\n'
        # Never the last tab (it would close the window): a lone test tab gets a blank tab beside it first.
        f"if n < 2 then\nset u to URL of tab 1 of front window\n"
        f'if u is missing value or not ({tests}) then return "none"\n'
        f"make new tab at end of tabs of front window\nset n to 2\nend if\n"
        f"repeat with i from n to 1 by -1\nset u to URL of tab i of front window\n"
        f'if u is not missing value and ({tests}) then\nclose tab i of front window\nreturn "closed"\nend if\n'
        'end repeat\nreturn "none"\nend tell'
    )
    closed = 0
    for _ in range(10):
        if _osascript(script) != "closed":
            break
        closed += 1
    return closed


def finder_state() -> dict[str, Any]:
    path = _osascript(
        'tell application "Finder"\nif (count Finder windows) = 0 then return ""\n'
        'try\nreturn POSIX path of (target of front Finder window as alias)\non error\nreturn "(not a folder)"\n'
        "end try\nend tell"
    )
    return {**app_state(BUNDLES["finder"]), "front_path": path.rstrip("/").replace(str(_home()), "~")}


def _home() -> str:
    import os

    return os.path.expanduser("~")


# --- S23b (ADR-0027): System Settings, Word, Excel ---------------------------------------------------------------


def _title_key(t: str) -> str:
    return "".join(t.replace("\u2011", "-").replace("&", "and").lower().split())


def settings_state() -> dict[str, Any]:
    import ApplicationServices as AS

    pid = _running_pid(BUNDLES["settings"])
    title = ""
    if pid is not None:
        w = _ax(AS.AXUIElementCreateApplication(pid), "AXFocusedWindow")
        title = str(_ax(w, "AXTitle") or "") if w is not None else ""
    return {**app_state(BUNDLES["settings"]), "pane": _title_key(title)}


_OFFICE = {
    "word": ("Microsoft Word", "documents", "content of text object of active document"),
    "excel": ("Microsoft Excel", "workbooks", 'value of range "A1" of active sheet'),
}


def office_docs(key: str) -> list[str]:
    app, coll, _ = _OFFICE[key]
    if _running_pid(BUNDLES[key]) is None:
        return []
    out = _osascript(
        f'tell application "{app}"\nset AppleScript\'s text item delimiters to linefeed\n'
        f"return (name of every {coll[:-1]}) as text\nend tell",
        timeout=60,
    )
    return [n for n in out.splitlines() if n]


def office_state(key: str, baseline: list[str]) -> dict[str, Any]:
    app, _, text_expr = _OFFICE[key]
    docs = office_docs(key)
    text = ""
    if docs:
        text = _osascript(
            f'tell application "{app}"\ntry\nreturn ({text_expr}) as text\non error\nreturn ""\nend try\nend tell',
            timeout=60,
        )
    return {**app_state(BUNDLES[key]), "new_docs": len([d for d in docs if d not in baseline]), "text": text.strip()}


def office_close_new(key: str, baseline: list[str]) -> None:
    """Closes, without saving, the documents / workbooks that weren't open before the first case (the run's)."""
    app, coll, _ = _OFFICE[key]
    for name in office_docs(key):
        if name in baseline:
            continue
        esc = name.replace('"', '\\"')
        kind = coll[:-1]
        _osascript(f'tell application "{app}" to close {kind} "{esc}" saving no', timeout=60)


def _wa_key(t: str) -> str:
    import re

    t = t.replace("\u200e", "").replace("\u200f", "")
    t = re.sub(r"\(\s*you\s*\)", "", t, flags=re.I)
    return " ".join(t.lower().split())


def _wa_parts() -> tuple[Any, Any]:
    """WhatsApp's open-chat header and message box (AX, in the checker's own process). Nothing else is read."""
    import ApplicationServices as AS

    pid = _running_pid(BUNDLES["whatsapp"])
    if pid is None:
        return None, None
    app = AS.AXUIElementCreateApplication(pid)
    w = _ax(app, "AXFocusedWindow") or _ax(app, "AXMainWindow")
    if w is None:
        return None, None
    header = box = None
    for e in _walk(w):
        ident = _ax(e, "AXIdentifier")
        if ident == "NavigationBar_HeaderViewButton":
            header = e
        elif ident == "ChatBar_ComposerTextView":
            box = e
    return header, box


def whatsapp_state() -> dict[str, Any]:
    header, box = _wa_parts()
    title = ""
    if header is not None:
        title = next((str(_ax(header, k)) for k in ("AXTitle", "AXDescription") if _ax(header, k)), "")
    return {
        **app_state(BUNDLES["whatsapp"]),
        "open_chat": _wa_key(title),
        "composer": str(_ax(box, "AXValue") or "") if box is not None else None,
    }


def whatsapp_close_chat() -> None:
    """Closes the open chat (Esc to WhatsApp's process only), so the case must open the chat itself."""
    import Quartz  # type: ignore[import-untyped]

    pid = _running_pid(BUNDLES["whatsapp"])
    if pid is None:
        return
    for down in (True, False):
        Quartz.CGEventPostToPid(pid, Quartz.CGEventCreateKeyboardEvent(None, 53, down))
        time.sleep(0.05)
    time.sleep(0.6)


def whatsapp_clear_test_draft() -> bool:
    """Empties the message box only when it holds a test draft (text with the test prefix). Never Return."""
    import ApplicationServices as AS

    _, box = _wa_parts()
    if box is None:
        return False
    v = str(_ax(box, "AXValue") or "")
    if TEST_PREFIX.lower() not in v.lower():
        return False
    AS.AXUIElementSetAttributeValue(box, "AXValue", "")  # the box takes value writes (S23b)
    time.sleep(0.2)
    return TEST_PREFIX.lower() not in str(_ax(box, "AXValue") or "").lower()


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
        # S23: other apps the case's assertions read (`checks` precondition), and what to clean up on close.
        self.checks: list[str] = []
        self._dirty: set[str] = set()
        self._url_before: dict[str, str] = {}
        self._textedit_baseline: list[str] | None = None
        self.textedit_files_left: list[str] = []
        self._office_baseline: dict[str, list[str]] = {}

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
            st["reminders"] = {**reminders_state(), **reminders_due()}
        if self.app == "notes" or self.start == "notes" or "notes" in self.checks:
            st["notes_items"] = notes_items()
        if "calendar" in self.checks:
            st["calendar"] = calendar_items()
        if "textedit" in (self.app, self.start) or "textedit" in self.checks:
            st["textedit"] = textedit_state()
        if "finder" in self.checks:
            st["finder"] = finder_state()
        if "settings" in self.checks:
            st["settings"] = settings_state()
        if "whatsapp" in self.checks:
            st["whatsapp"] = whatsapp_state()
        for key in _OFFICE:
            if key in self.checks:
                st[key] = office_state(key, self._office_baseline.get(key, []))
        for key in BROWSERS:
            if key in self.checks:
                st.setdefault(key, browser_state(key))
                st[key]["last_url"] = _last_tab_url(key)
                before = self._url_before.get(key)
                st[key]["url_before"] = before
                st[key]["url_changed"] = st[key]["last_url"] != before
                # A new page: a tab was added, or the reused tab was blank (never a real page of the user's replaced).
                _, blank = BROWSERS[key]
                was_blank = before is None or before in blank or before.startswith("favorites://")
                st[key]["new_page"] = bool(st[key].get("tabs_added", 0) >= 1 or was_blank)
        return {"state": st, "events": []}

    def reset(self, **params: Any) -> dict[str, Any]:
        self.checks = list(params.get("checks") or [])
        for key in _OFFICE:
            if key in self.checks and key not in self._office_baseline:
                # Running first (a cold Office launch opens its own startup document, S23b): the documents open now
                # are the user's or the app's own and are never touched; the run's are counted from here.
                if _running_pid(BUNDLES[key]) is None:
                    subprocess.run(["/usr/bin/open", "-g", "-b", BUNDLES[key]], check=False)
                    deadline = time.monotonic() + 30
                    while _running_pid(BUNDLES[key]) is None and time.monotonic() < deadline:
                        time.sleep(0.5)
                    time.sleep(5.0)  # its startup document
                self._office_baseline[key] = office_docs(key)
        if ("textedit" in self.checks or "textedit" in (params.get("app"), params.get("start_in"))) and (
            self._textedit_baseline is None
        ):
            self._textedit_baseline = textedit_docs()  # the user's documents before any TextEdit case
        self._clean_test_data()
        out = self._reset_app(**params)
        for key in BROWSERS:
            if key in self.checks:
                close_test_tabs(key)
                self._url_before[key] = _last_tab_url(key)
        if "whatsapp" in self.checks:  # no chat open: the case must find and open it (S23b gate review)
            whatsapp_close_chat()
            st0 = whatsapp_state()
            if st0["open_chat"]:
                raise BenchError("a WhatsApp chat is still open (its name is not recorded)")
        if "finder" in self.checks:  # a known front window (Home) that no case's folder is
            subprocess.run(["/usr/bin/open", _home()], check=False)
            time.sleep(0.8)
        if "textedit" in self.checks and params.get("app") != "textedit":
            self._dirty.add("textedit")
            textedit_reset()  # a fresh empty document 1, then the start app comes back in front
            app_reset(BUNDLES[params.get("app") or "finder"], "window")
        start, start_state = params.get("start_in"), params.get("start_state")
        if start and start_state:  # the app in front when the command is given (set up last)
            if start not in BUNDLES:
                raise BenchError(f"unknown start app {start!r}")
            if start == "textedit":  # a new empty document in front (TextEdit may open with its Open panel)
                self._dirty.add("textedit")
                textedit_reset()
            else:
                app_reset(BUNDLES[start], start_state)
        self.start = start
        return out

    def _reset_app(self, **params: Any) -> dict[str, Any]:
        self.app = params.get("app")
        if self.app == "calculator":
            calculator_reset(params.get("app_state") or "window")
        elif self.app == "notes":
            app_reset(BUNDLES["notes"], params.get("app_state") or "window")
        elif self.app == "textedit":
            self._dirty.add("textedit")
            textedit_reset()
        elif self.app == "finder":
            app_reset(BUNDLES["finder"], "window")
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
            # The previous case's reminder may show up late: delete until none is left (at most ~6 s).
            _quit(BUNDLES["reminders"])  # fresh from the store (see reminders_state), then delete
            _osascript(_REMINDERS_DELETE)
            subprocess.run(["/usr/bin/open", "-b", BUNDLES["reminders"]], check=False)
            time.sleep(1.0)
        else:
            raise BenchError(f"unknown real app {self.app!r}")
        return {"ok": True}

    def _clean_test_data(self) -> None:
        """Before each case and on close: the test notes / events / reminders and TextEdit documents made so far."""
        if "whatsapp" in self.checks or "whatsapp" in self._dirty:
            self._dirty.add("whatsapp")
            whatsapp_clear_test_draft()
        for key in _OFFICE:
            if key in self._office_baseline:
                office_close_new(key, self._office_baseline[key])
        if "notes" in (self.app, self.start) or "notes" in self.checks or "notes" in self._dirty:
            self._dirty.add("notes")
            _osascript(_NOTES_DELETE)
        if "calendar" in self.checks or "calendar" in self._dirty:
            self._dirty.add("calendar")
            _osascript(_CALENDAR_DELETE, timeout=60)
        if ("textedit" in self._dirty or "textedit" in self.checks) and self._textedit_baseline is not None:
            self._dirty.add("textedit")
            for name in textedit_close_new(self._textedit_baseline):
                if name not in self.textedit_files_left:
                    self.textedit_files_left.append(name)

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
        try:
            self.checks = []
            self._clean_test_data()
            for key in self._url_before:
                close_test_tabs(key)
        except BenchError:
            pass
        if self.textedit_files_left:
            import sys

            print(
                "TextEdit documents the run made (closed; may remain as autosaved files in iCloud TextEdit): "
                + ", ".join(self.textedit_files_left),
                file=sys.stderr,
            )
