"""voxos-brain entry point.

serve   run the IPC server (normally launched by VoxOS.app; token on stdin line 1, see docs/IPC.md)
ping    measure ping/pong RTT (--launch starts a brain the way the app does)
config  print the config path and effective config
perceive  dev tool: attach the built VoxOS app to an in-process brain and print one perceive.result
providers provider health; --live makes one real call per provider (spends a few OpenRouter tokens)
run     dev: run one text command end to end through the built VoxOS app (planner calls cost credit)
resume  dev: resume an unfinished task from its checkpoint (`tasks` lists them)
tasks   list unfinished tasks in tasks.db
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import logging
import os
import signal
import sys

from voxos_brain import __version__
from voxos_brain.config import config_path, load_config, logs_dir, save_config, support_dir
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
    from voxos_brain.voice.service import VoiceService

    voice = VoiceService(
        server, cfg
    )  # push-to-talk → tasks (PRD §6); providers are built at the first command
    from voxos_brain.console import ConsoleService

    ConsoleService(  # Console, Settings (incl. Privacy & data)
        server, cfg, home=support_dir(), providers=lambda: voice._providers, busy=lambda: voice.running
    )
    from voxos_brain.control import ControlServer

    # Other agents (MCP) reach the brain here (ADR-0031), only when the user turned it on.
    control = ControlServer(voice, support_dir()) if cfg.agents.allow_control else None
    if control is not None:
        try:
            await control.start()
        except OSError:
            log.exception("control channel unavailable")  # the app works without it
            control = None

    async def retention() -> None:
        """PRD §8 retention: at start, then daily (ADR-0018). Never during a task."""
        from voxos_brain.trust.data import Paths, apply_retention

        while True:
            if not voice.running:
                try:
                    await asyncio.to_thread(apply_retention, Paths(support_dir(), logs_dir()), cfg)
                except Exception:
                    log.exception("retention failed")
                await asyncio.sleep(86_400)
            else:
                await asyncio.sleep(600)

    retention_task = asyncio.create_task(retention())
    port = await server.start()
    print(f"VOXOS_BRAIN_READY {json.dumps({'port': port, 'pid': os.getpid()})}", flush=True)
    log.info("brain ready", extra={"version": __version__, "mode": cfg.mode})
    try:
        await stop.wait()
    finally:
        retention_task.cancel()
        if control is not None:
            await control.stop()
        await voice.aclose()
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


def _result_json(res: object) -> str:
    from dataclasses import asdict

    out = asdict(res)  # type: ignore[call-overload]
    out["steps"] = [
        {"id": s["step_id"], "outcome": s["outcome"], "attempts": s["attempts"], "error": s["error"]}
        for s in out["steps"]
    ]
    return json.dumps(out, indent=2, ensure_ascii=False, default=str)


async def _run_task(args: argparse.Namespace) -> int:
    from pathlib import Path

    from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, attached_app
    from voxos_brain.loops.conversation import Conversation
    from voxos_brain.loops.session import PolicyConversation, TTYConversation, task_session

    cfg = load_config()
    binary = Path(args.app) if args.app else DEFAULT_APP_BINARY
    conv: Conversation = (
        PolicyConversation(confirm_answer=args.yes, handoff_answer=False)
        if args.non_interactive
        else TTYConversation()
    )
    async with (
        attached_app(binary) as server,
        task_session(server, cfg, conv, bundle_id=args.bundle_id) as ts,
    ):
        if args.cmd == "run":
            print(f"task {args.task_id or '(new)'}", file=sys.stderr, flush=True)
            res = await ts.runner.run(args.text, task_id=args.task_id)
        else:
            res = await ts.runner.resume(args.task_id)
    print(_result_json(res))
    return 0 if res.status.value == "done" else 1


async def _batch(args: argparse.Namespace) -> int:
    """Batch mode from a file (flow F without the file picker): mapping → confirm → rows → new XLSX."""
    from pathlib import Path

    from voxos_brain.ipc.attach import DEFAULT_APP_BINARY, attached_app
    from voxos_brain.loops.conversation import AuditedConversation, Conversation
    from voxos_brain.loops.session import PolicyConversation, TTYConversation, task_session
    from voxos_brain.skills.batch import BatchError, BatchRunner
    from voxos_brain.skills.heal import Healer
    from voxos_brain.skills.replay import SkillReplayer

    cfg = load_config()
    binary = Path(args.app) if args.app else DEFAULT_APP_BINARY
    conv: Conversation = (
        PolicyConversation(confirm_answer=args.yes, handoff_answer=False)
        if args.non_interactive
        else TTYConversation()
    )
    async with (
        attached_app(binary) as server,
        task_session(server, cfg, conv, bundle_id=args.bundle_id) as ts,
    ):
        tr = ts.runner
        assert tr.skills is not None
        audited = AuditedConversation(conv, ts.audit, source="batch")

        def replayer() -> SkillReplayer:
            return SkillReplayer(
                server,
                audited,
                senses=tr.senses,
                risk_gate=tr.risk,
                preview_ms=cfg.timeouts.preview_ms,
                healer=Healer.for_models(
                    tr.planner.llm, tr.gate.second, cfg.thresholds, tr.decisions, shadow=tr.gate.selector
                ),
            )

        async def say(text: str) -> None:
            print(text, file=sys.stderr, flush=True)

        runner = BatchRunner(
            tr.skills,
            audited,
            replayer,
            home=support_dir(),
            say=say,
            audit=ts.audit,
            recorder=ts.recorder,
            bundle_id=args.bundle_id,
        )
        try:
            if args.resume:
                st = runner.batches.load(args.resume)
            else:
                plan = runner.plan(args.skill, Path(args.file).expanduser())  # noqa: ASYNC240 (CLI start-up)
                if not await runner.confirm(plan, task_id="batch"):
                    print(json.dumps({"status": "declined"}))
                    return 1
                st = runner.start(plan)
            res = await runner.run(st)
        except (BatchError, FileNotFoundError, ValueError) as e:
            print(json.dumps({"status": "error", "error": str(e)}))
            return 1
    print(
        json.dumps(
            {
                "batch_id": res.state.batch_id,
                "output": str(res.output) if res.output else None,
                "counts": res.state.counts(),
                "summary": res.summary,
            },
            ensure_ascii=False,
        )
    )
    return 0 if not res.state.stopped else 1


def _skills(args: argparse.Namespace) -> int:
    from voxos_brain.skills.store import SkillStore
    from voxos_brain.skills.versions import rollback

    store = SkillStore(support_dir() / "skills")
    if args.rollback:
        slug, version = args.rollback
        s = rollback(store, slug, int(version))
        print(json.dumps({"skill": s.skill, "active": s.version}))
        return 0
    for latest in store.all():
        for v in store.versions(latest.skill):
            st = v.stats
            print(
                json.dumps(
                    {
                        "skill": v.skill,
                        "version": v.version,
                        "title": v.title,
                        "status": v.status.value if v.status else None,
                        "runs": st.runs if st else 0,
                        "success_rate": st.success_rate if st else None,
                        "healed_from": v.provenance.healed_from,
                    },
                    ensure_ascii=False,
                )
            )
    return 0


def _audit_cmd(args: argparse.Namespace) -> int:
    """`audit verify` (exit 1 when the chain is broken), `audit show [TASK]`, `audit export` (JSONL)."""
    from dataclasses import asdict

    from voxos_brain.trust.audit import AuditLog

    audit = AuditLog(support_dir() / "audit.db")
    try:
        if args.action == "verify":
            v = audit.verify()
            print(json.dumps(v.as_dict()))
            return 0 if v.ok else 1
        for rec in audit.records(task_id=args.task_id if args.action == "show" else None):
            print(json.dumps(asdict(rec), ensure_ascii=False))
        return 0
    finally:
        audit.close()


def _tasks() -> int:
    from voxos_brain.memory.tasks import TaskStore

    store = TaskStore(support_dir() / "tasks.db")
    for task_id, status, updated in store.active():
        loaded = store.load(task_id)
        goal = loaded[0].goal if loaded else ""
        print(
            json.dumps(
                {"task_id": task_id, "status": status, "updated_ms": updated, "goal": goal},
                ensure_ascii=False,
            )
        )
    store.close()
    return 0


def _notes(args: argparse.Namespace) -> int:
    """`notes [list]`, `notes add APP TEXT`, `notes remove APP [N]`, `notes clear` (ADR-0031)."""
    from voxos_brain.memory.app_notes import AppNotes, NotesError

    notes = AppNotes(support_dir() / "app_notes.json")
    try:
        if args.action == "add":
            if not (args.app and args.text):
                print("usage: notes add APP TEXT", file=sys.stderr)
                return 2
            notes.add(args.app, args.text)
        elif args.action == "remove":
            if not args.app:
                print("usage: notes remove APP [N]", file=sys.stderr)
                return 2
            index = int(args.text) if args.text else None
            print(f"removed {notes.remove(args.app, index)}")
        elif args.action == "clear":
            notes.clear()
    except (NotesError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1
    current = notes.load()
    if args.json:
        print(json.dumps(current, ensure_ascii=False, indent=1))
    else:
        for app, items in current.items():
            print(app)
            for i, n in enumerate(items, 1):
                print(f"  {i}. {n}")
        if not current:
            print("no notes")
    return 0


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
    for name in ("run", "resume"):
        pr = sub.add_parser(name, help=f"dev: {name} a task through the built VoxOS app")
        if name == "run":
            pr.add_argument("text", help="the command, as the user would say it")
            pr.add_argument("--task-id", help="task id to use (default: generated)")
        else:
            pr.add_argument("task_id")
        pr.add_argument("--bundle-id", help="the task's app (default: the frontmost app other than VoxOS)")
        pr.add_argument("--non-interactive", action="store_true", help="no prompts: decline choices/handoffs")
        pr.add_argument("--yes", action="store_true", help="with --non-interactive: confirm high-risk steps")
        pr.add_argument("--app", help="VoxOS binary (default: build/VoxOS.app/Contents/MacOS/VoxOS)")
    sub.add_parser("tasks", help="list unfinished tasks")
    pa = sub.add_parser("audit", help="audit log: verify the hash chain, show a task's records, export JSONL")
    pa.add_argument("action", choices=["verify", "show", "export"])
    pa.add_argument("task_id", nargs="?", help="with show: only this task's (or batch's) records")
    pb = sub.add_parser(
        "batch", help="run a taught skill for every row of a CSV/XLSX file (writes a new XLSX)"
    )
    pb.add_argument("skill", nargs="?", help="the skill's name (see `skills`)")
    pb.add_argument("file", nargs="?", help="the .csv or .xlsx file (read only; never written)")
    pb.add_argument("--resume", metavar="BATCH_ID", help="continue a stopped batch from its checkpoint")
    pb.add_argument("--bundle-id", help="the skill's app")
    pb.add_argument("--non-interactive", action="store_true", help="no prompts: decline handoffs")
    pb.add_argument("--yes", action="store_true", help="with --non-interactive: approve the mapping")
    pb.add_argument("--app", help="VoxOS binary (default: build/VoxOS.app/Contents/MacOS/VoxOS)")
    ps = sub.add_parser("skills", help="list taught skills and their versions")
    ps.add_argument(
        "--rollback", nargs=2, metavar=("SKILL", "VERSION"), help="make that version the active one"
    )
    sub.add_parser("mcp", help="MCP server over stdio for other agents (needs the mcp extra; VoxOS running)")
    pm = sub.add_parser("models", help="OpenRouter models that can plan (structured outputs + images)")
    pm.add_argument("--refresh", action="store_true")
    pm.add_argument("--all", action="store_true", help="also models that can't plan")
    pm.add_argument("--use", metavar="ID", help="plan with this model (checked against the live list)")
    pk = sub.add_parser("picks", help="choose the default planner from bake-off eval reports")
    pk.add_argument("--baseline", required=True, help="the current default planner model id")
    pk.add_argument(
        "--model",
        nargs="+",
        action="append",
        required=True,
        metavar="ID_THEN_REPORTS",
        help="a model id followed by its report folders (repeat per model)",
    )
    pk.add_argument("--out", default="model_picks.json")
    pn = sub.add_parser("notes", help="per-app notes: instructions the planner follows in one app only")
    pn.add_argument("action", nargs="?", choices=["list", "add", "remove", "clear"], default="list")
    pn.add_argument("app", nargs="?", help="bundle id (com.apple.mail) or app name (Mail)")
    pn.add_argument("text", nargs="?", help="with add: the note; with remove: its number (default: all)")
    pn.add_argument("--json", action="store_true")
    pd = sub.add_parser("doctor", help="what is missing, and how to fix it (exit 1 when something is)")
    pd.add_argument("--json", action="store_true")
    prp = sub.add_parser("report", help="a diagnostic report for a bug (keys and tokens removed)")
    prp.add_argument("--lines", type=int, default=200, help="log lines per file")
    from voxos_brain.learning import cli as learn_cli

    learn_cli.add_parser(sub)
    args = p.parse_args(argv)

    if args.cmd == "serve":
        from voxos_brain.providers.secrets import adopt_handed_keys

        adopt_handed_keys()  # before anything can start a child process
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
    elif args.cmd in ("run", "resume"):
        setup_logging(os.environ.get("VOXOS_LOG_LEVEL", "warning"))
        sys.exit(asyncio.run(_run_task(args)))
    elif args.cmd == "tasks":
        sys.exit(_tasks())
    elif args.cmd == "audit":
        sys.exit(_audit_cmd(args))
    elif args.cmd == "batch":
        if not args.resume and not (args.skill and args.file):
            p.error("batch needs SKILL and FILE, or --resume BATCH_ID")
        setup_logging(os.environ.get("VOXOS_LOG_LEVEL", "warning"))
        sys.exit(asyncio.run(_batch(args)))
    elif args.cmd == "skills":
        sys.exit(_skills(args))
    elif args.cmd == "mcp":
        setup_logging("warning")  # stderr only: stdout carries MCP messages
        if importlib.util.find_spec("mcp") is None:
            print("The MCP server needs the mcp extra: cd brain && uv sync --extra mcp", file=sys.stderr)
            sys.exit(2)
        from voxos_brain.mcp_server import run as run_mcp

        run_mcp()
    elif args.cmd == "models":
        from voxos_brain.providers.catalog import load as load_catalog

        models, source = load_catalog(
            support_dir(), base_url=load_config().openrouter.base_url, refresh=args.refresh
        )
        if args.use:
            chosen = next((m for m in models if m.id == args.use), None)
            why = "is not in the model list" if chosen is None else chosen.why_not
            if chosen is None or why is not None:
                sys.exit(f"{args.use} {why}; nothing changed")
            cfg = load_config()
            cfg.models.planner = chosen.id
            save_config(cfg)
            print(f"planner: {chosen.id} (restart VoxOS to use it)")
            return
        shown = [m for m in models if args.all or m.can_plan]
        for m in sorted(
            shown, key=lambda m: (m.prompt_usd_per_mtok is None, m.prompt_usd_per_mtok or 0, m.id)
        ):
            price = (
                f"${m.prompt_usd_per_mtok}/{m.completion_usd_per_mtok} per Mtok"
                if m.prompt_usd_per_mtok is not None
                else "price varies"
            )
            print(f"{m.id:55} {price}")
        print(f"{len(shown)} of {len(models)} models ({source})", file=sys.stderr)
    elif args.cmd == "picks":
        from pathlib import Path

        from voxos_brain.providers.picks import ModelScore, PicksError, SuiteRun, pick, write

        try:
            scores = [ModelScore(g[0], [SuiteRun.load(Path(d)) for d in g[1:]]) for g in args.model]
            result = pick(scores, args.baseline)
        except (PicksError, OSError, ValueError) as e:
            sys.exit(f"no pick: {e}")
        write(result, args.baseline, Path(args.out))
        print(f"{result.model}: {result.why}")
    elif args.cmd == "notes":
        sys.exit(_notes(args))
    elif args.cmd == "doctor":
        from voxos_brain.doctor import doctor_main

        sys.exit(doctor_main(args.json))
    elif args.cmd == "report":
        from voxos_brain.doctor import report

        sys.stdout.write(report(log_lines=args.lines))
    elif args.cmd == "learn":
        setup_logging("warning")
        sys.exit(learn_cli.run(args))
    elif args.cmd == "config":
        cfg = load_config()
        print(f"# {config_path()}")
        print(json.dumps(cfg.model_dump(), indent=2))


if __name__ == "__main__":
    main()
