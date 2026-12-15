"""The VoxOS Chrome profile (PRD §4.3 "Browser setup (T3)", ADR-0014).

A separate user-data directory under the support dir, launched with remote debugging on a local port chosen
by the OS (`--remote-debugging-port=0`; Chrome writes the port to `DevToolsActivePort`). The user's main
profile is never touched: since Chrome 136 the debugging switches are ignored on the default profile anyway.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from voxos_brain.config import Browser, support_dir

log = logging.getLogger("voxos.browser")

FLAGS = (
    "--remote-debugging-address=127.0.0.1",
    "--remote-debugging-port=0",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-features=Translate",
    # The VoxOS Chrome often works behind other windows: keep its pages rendering (DOM actions wait for
    # animation frames) and its timers running.
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
)


class BrowserUnavailable(RuntimeError):
    """Chrome is missing, would not start, or its debugging port does not answer."""


@dataclass(frozen=True)
class Endpoint:
    port: int
    pid: int | None

    @property
    def http(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def profile_dir() -> Path:
    path = support_dir() / "browser" / "chrome-profile"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _pid_alive(pid: int) -> bool:
    try:
        # Reap it if it is our own exited child (else it lingers as a zombie and looks alive).
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_endpoint(profile: Path) -> Endpoint | None:
    port_file = profile / "DevToolsActivePort"
    try:
        port = int(port_file.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    pid: int | None = None
    try:
        pid = int((profile / "voxos.pid").read_text().strip())
    except (OSError, ValueError):
        pid = None
    if pid is not None and not _pid_alive(pid):
        return None
    return Endpoint(port, pid)


def _answers(ep: Endpoint) -> bool:
    try:
        r = httpx.get(f"{ep.http}/json/version", timeout=1.0)
    except httpx.HTTPError:
        return False
    return r.status_code == 200 and "webSocketDebuggerUrl" in r.text


def ensure_tab(ep: Endpoint) -> bool:
    """Chrome on macOS keeps running with no window; CDP then has no default context to attach to. Open a
    blank tab in that case. True if one was opened."""
    try:
        targets = httpx.get(f"{ep.http}/json/list", timeout=2.0).json()
    except (httpx.HTTPError, ValueError):
        return False
    if any(t.get("type") == "page" for t in targets):
        return False
    try:
        httpx.put(f"{ep.http}/json/new?about:blank", timeout=2.0)
    except httpx.HTTPError:
        return False
    return True


def _profile_pids(profile: Path) -> list[int]:
    """Chrome processes started on this profile: only VoxOS's own browser uses it."""
    try:
        out = subprocess.run(  # noqa: S603 - fixed binary, the profile path as a literal pattern
            ["/usr/bin/pgrep", "-f", "--", re.escape(f"--user-data-dir={profile}") + "( |$)"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit() and int(x) != os.getpid()]


def _stop_stale(profile: Path, wait_s: float = 5.0) -> None:
    """The VoxOS Chrome is up but its debugging port doesn't answer (hung, or its port file is gone): a new
    launch on the same profile would only hand off to it and exit (S21). Stop that instance — VoxOS's own
    profile, never the user's — then launch fresh."""
    pids = _profile_pids(profile)
    if not pids:
        return
    log.warning("browser.stale: stopping the unresponsive VoxOS Chrome", extra={"pids": pids})
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and _profile_pids(profile):
        time.sleep(0.1)
    for pid in _profile_pids(profile):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


def running(profile: Path | None = None) -> Endpoint | None:
    """The VoxOS Chrome's debugging endpoint if it is up, else None."""
    ep = _read_endpoint(profile or profile_dir())
    return ep if ep is not None and _answers(ep) else None


def launch(
    cfg: Browser, profile: Path | None = None, url: str = "about:blank", extra_args: tuple[str, ...] = ()
) -> Endpoint:
    """Start the VoxOS Chrome (or reuse it if it is up). Chrome outlives the brain (its own session)."""
    profile = profile or profile_dir()
    ep = running(profile)
    if ep is not None:
        return ep
    if not Path(cfg.chrome_path).exists():
        raise BrowserUnavailable(f"Chrome not found at {cfg.chrome_path}")
    _stop_stale(profile)
    port_file = profile / "DevToolsActivePort"
    port_file.unlink(missing_ok=True)
    proc = subprocess.Popen(  # noqa: S603 - fixed binary from config, no shell
        [cfg.chrome_path, f"--user-data-dir={profile}", *FLAGS, *extra_args, url],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    (profile / "voxos.pid").write_text(str(proc.pid))
    deadline = time.monotonic() + cfg.launch_timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise BrowserUnavailable(f"Chrome exited at launch (code {proc.returncode})")
        ep = _read_endpoint(profile)
        if ep is not None and _answers(ep):
            log.info("browser.launched", extra={"pid": proc.pid, "port": ep.port})
            return ep
        time.sleep(0.1)
    raise BrowserUnavailable(f"Chrome did not open its debugging port within {cfg.launch_timeout_s:.0f} s")


def quit_browser(profile: Path | None = None) -> bool:
    """Terminate the VoxOS Chrome this profile launched (tests, evals). True if one was running."""
    profile = profile or profile_dir()
    ep = _read_endpoint(profile)
    if ep is None or ep.pid is None:
        return False
    try:
        os.kill(ep.pid, 15)
    except ProcessLookupError:
        return False
    for _ in range(50):
        if not _pid_alive(ep.pid):
            break
        time.sleep(0.1)
    (profile / "DevToolsActivePort").unlink(missing_ok=True)
    return True
