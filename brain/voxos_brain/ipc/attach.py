"""Run a brain in-process and attach a real VoxOS app binary to it (`VoxOS --attach-brain`).

Used by `python -m voxos_brain perceive` and the live end-to-end tests: the brain normally runs under the
app's supervisor, which leaves no way for a test to drive brain → app requests. Here the roles are reversed
for development only: the brain starts first and the app connects to it from `$VOXOS_HOME/ipc.json`.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import tempfile
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from voxos_brain.ipc.server import BrainServer

REPO = Path(__file__).resolve().parents[3]
DEFAULT_APP_BINARY = REPO / "build" / "VoxOS.app" / "Contents" / "MacOS" / "VoxOS"


@asynccontextmanager
async def attached_app(
    app_binary: Path = DEFAULT_APP_BINARY,
    connect_timeout: float = 15.0,
    env: dict[str, str] | None = None,
    keep_logs: Path | None = None,
    args: Sequence[str] = (),
) -> AsyncIterator[BrainServer]:
    """`keep_logs`: copy the app's log (voxos.jsonl) there before the temporary home is removed."""
    if not os.path.exists(app_binary):  # noqa: ASYNC240 (dev tool, one stat before anything starts)
        raise FileNotFoundError(f"{app_binary} not found: run `make app` first")
    home = Path(tempfile.mkdtemp(prefix="voxos-attach-"))
    server = BrainServer(secrets.token_hex(32), home / "ipc.json")
    await server.start()
    proc = await asyncio.create_subprocess_exec(
        str(app_binary),
        "--attach-brain",
        *args,
        env={**os.environ, **(env or {}), "VOXOS_HOME": str(home)},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
    )
    server.attached_pid = proc.pid
    try:
        try:
            await server.wait_for_client(connect_timeout)
        except TimeoutError:
            raise RuntimeError(f"app did not connect (exit code {proc.returncode})") from None
        yield server
    finally:
        await server.stop()  # closes the socket; the app exits when its brain goes away
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            proc.terminate()
            await proc.wait()
        if keep_logs is not None and (home / "logs" / "voxos.jsonl").exists():
            keep_logs.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(home / "logs" / "voxos.jsonl", keep_logs)
        shutil.rmtree(home, ignore_errors=True)
