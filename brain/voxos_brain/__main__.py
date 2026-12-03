"""voxos-brain entry point.

serve   run the IPC server (normally launched by VoxOS.app; token on stdin line 1, see docs/IPC.md)
ping    measure ping/pong RTT (--launch starts a brain the way the app does)
config  print the config path and effective config
perceive  dev tool: attach the built VoxOS app to an in-process brain and print one perceive.result
providers provider health; --live makes one real call per provider (spends a few OpenRouter tokens)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys

from voxos_brain import __version__
from voxos_brain.config import config_path, load_config, logs_dir, support_dir
from voxos_brain.telemetry.logging import setup_logging
from voxos_brain.telemetry.tracing import setup_tracing

log = logging.getLogger("voxos.main")


def _read_token() -> str:
    line = sys.stdin.readline().strip()
    if not line:
        sys.exit("voxos-brain: expected the IPC token on stdin line 1 (see docs/IPC.md)")
    return line


async def _serve(token: str, watch_stdin: bool) -> None:
    from voxos_brain.ipc.server import BrainServer
    from voxos_brain.learning.decision_log import DecisionLog

    cfg = load_config()
    decisions = DecisionLog(support_dir() / "voxos.db")  # schema created/migrated at start (PRD §9.1)
    server = BrainServer(token, support_dir() / "ipc.json", mode=cfg.mode)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    if watch_stdin:
        # The app keeps our stdin open; EOF means the app is gone, so we must not outlive it.
        reader = asyncio.StreamReader()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)

        async def watch() -> None:
            while await reader.read(4096):
                pass
            log.info("stdin closed; shutting down")
            stop.set()

        watcher = asyncio.create_task(watch())
    port = await server.start()
    print(f"VOXOS_BRAIN_READY {json.dumps({'port': port, 'pid': os.getpid()})}", flush=True)
    log.info("brain ready", extra={"version": __version__, "mode": cfg.mode})
    try:
        await stop.wait()
    finally:
        await server.stop()
        decisions.close()
        if watch_stdin:
            watcher.cancel()
        log.info("brain stopped")


async def _ping(n: int, launch: bool) -> int:
    from voxos_brain.ipc.client import BrainClient, launch_brain, read_ipc_file, summarize

    brain = await launch_brain() if launch else None
    port, token = (brain.port, brain.token) if brain else read_ipc_file(support_dir() / "ipc.json")
    try:
        async with BrainClient(port, token) as client:
            for _ in range(10):  # warm-up, excluded
                await client.ping()
            rtts = [await client.ping() for _ in range(n)]
    finally:
        if brain:
            await brain.stop()
    result = summarize(rtts)
    print(json.dumps(result))
    return 0 if result["p95_ms"] < 10 else 1


async def _perceive(args: argparse.Namespace) -> int:
    from pathlib import Path

    from voxos_brain.brain.perception import PerceptionFailed, perceive
    from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, attached_app

    binary = Path(args.app) if args.app else DEFAULT_APP_BINARY
    async with attached_app(binary) as server:
        try:
            result = await perceive(
                server,
                scope=args.scope,
                goal=args.goal,
                bundle_id=args.bundle_id,
                settle=args.settle,
                include_text_bearing=args.text,
            )
        except PerceptionFailed as e:
            print(json.dumps({"error": e.code, "message": str(e)}))
            return 1
    print(result.model_dump_json(exclude_none=True, indent=2))
    return 0


async def _providers(live: bool) -> int:
    from voxos_brain.providers.smoke import run

    report = await run(load_config(write_default=False), live=live)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    healthy = all(h["ok"] for h in report["health"].values())
    calls_ok = all(report[k]["ok"] for k in ("planner", "selector", "second_opinion") if k in report)
    return 0 if healthy and calls_ok else 1


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="voxos-brain")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--no-stdin-watch", action="store_true", help="dev only: don't exit on stdin EOF")
    pg = sub.add_parser("ping")
    pg.add_argument("-n", type=int, default=200)
    pg.add_argument("--launch", action="store_true", help="launch a brain the way the app does")
    sub.add_parser("config")
    pc = sub.add_parser("perceive", help="dev: perceive an app through the built VoxOS app")
    pc.add_argument("--bundle-id", help="app to perceive (default: frontmost app other than VoxOS)")
    pc.add_argument("--goal")
    pc.add_argument("--scope", choices=["window", "app"], default="window")
    pc.add_argument("--settle", action="store_true")
    pc.add_argument("--text", action="store_true", help="include text-bearing elements")
    pc.add_argument("--app", help="VoxOS binary (default: build/VoxOS.app/Contents/MacOS/VoxOS)")
    pp = sub.add_parser("providers", help="provider health; --live makes one real call per provider")
    pp.add_argument("--live", action="store_true", help="one planner call + one decision per selector")
    args = p.parse_args(argv)

    if args.cmd == "serve":
        cfg = load_config()
        setup_logging(cfg.logging.level, logs_dir() / "brain.jsonl" if cfg.logging.to_file else None)
        setup_tracing(cfg.logging.otel_exporter)
        token = _read_token()
        asyncio.run(_serve(token, watch_stdin=not args.no_stdin_watch))
    elif args.cmd == "ping":
        setup_logging("warning")
        sys.exit(asyncio.run(_ping(args.n, args.launch)))
    elif args.cmd == "perceive":
        setup_logging("warning")
        sys.exit(asyncio.run(_perceive(args)))
    elif args.cmd == "providers":
        setup_logging("warning")
        sys.exit(asyncio.run(_providers(args.live)))
    elif args.cmd == "config":
        cfg = load_config()
        print(f"# {config_path()}")
        print(json.dumps(cfg.model_dump(), indent=2))


if __name__ == "__main__":
    main()
