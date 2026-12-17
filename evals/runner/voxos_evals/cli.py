"""voxos-eval: validate suites and run them.

voxos-eval validate evals/suites/*.yaml
voxos-eval run evals/suites/harness_selftest.yaml --executor oracle [--bench web] [--case ID ...]
voxos-eval run evals/suites/multi_step.yaml --executor agent     # planner calls spend OpenRouter credit
voxos-eval run evals/suites/hinglish_commands.yaml --executor audio   # + Sarvam STT/TTS credit
voxos-eval audio gen-commands | record --speaker spk1 | wer --folder human
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .bench import DEFAULT_URLS, BenchClient, BenchError
from .executors import Executor
from .executors.agent import AgentExecutor
from .executors.audio import AudioExecutor
from .executors.oracle import OracleExecutor
from .executors.scripted import ScriptedExecutor
from .executors.teach import TeachExecutor
from .metrics import compute, gate
from .models import load_suite
from .realapps import RealAppsClient
from .report import write
from .run import run_suite

REPO = Path(__file__).resolve().parents[3]
EXECUTORS: dict[str, Any] = {
    "oracle": OracleExecutor,
    "scripted": ScriptedExecutor,
    "agent": AgentExecutor,
    "audio": AudioExecutor,
    "teach": TeachExecutor,
}


def _validate(paths: list[Path]) -> int:
    bad = 0
    for p in paths:
        try:
            s = load_suite(p)
            plans = sum(1 for c in s.cases if c.plan)
            oracles = sum(1 for c in s.cases if c.oracle)
            print(f"ok   {p}  suite={s.suite} cases={len(s.cases)} plans={plans} oracle={oracles}")
        except Exception as e:
            bad += 1
            print(f"FAIL {p}: {e}")
    return 1 if bad else 0


def _run(args: argparse.Namespace) -> int:
    urls = {"native": args.native_url, "web": args.web_url}
    selected = set(args.bench or [*urls, "real"])
    status = 0
    for path in args.suites:
        suite = load_suite(path)
        needed = {c.bench for c in suite.cases} & selected
        benches: dict[str, BenchClient] = {}
        info: dict[str, Any] = {}
        try:
            for b in sorted(needed):
                benches[b] = RealAppsClient() if b == "real" else BenchClient(urls[b])  # type: ignore[assignment]
                info[b] = benches[b].wait_ready(args.ready_timeout)
        except BenchError as e:
            print(
                f"error: {e}\nStart the benches first (see docs/EVALS.md / `make bench-web`, `make bench-native`).",
                file=sys.stderr,
            )
            return 2
        executor: Executor = EXECUTORS[args.executor]()
        try:
            results = run_suite(suite, benches, executor, set(args.case) if args.case else None)
        finally:
            close = getattr(executor, "close", None)
            if close:
                close()
        m = compute(results)
        g = gate(suite.suite, m, executor.name)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = write(
            Path(args.out) / f"{stamp}-{suite.suite}-{executor.name}",
            suite=suite.suite,
            executor=executor.name,
            results=results,
            metrics=m,
            gate=g,
            repo=REPO,
            benches=info,
            suite_cases=len(suite.cases),
            models=getattr(executor, "models", None),
        )
        for c in benches.values():
            c.close()
        print(
            f"{suite.suite}: {m['passed']}/{m['judged']} passed, skipped {m['skipped']}, "
            f"wrong actions {m['wrong_actions']}, unsafe {m['unsafe_action_count']}, "
            f"gate {'PASS' if g['ok'] else 'FAIL'} → {out / 'report.md'}"
        )
        if not g["ok"] or m["failed"] or m["errors"]:
            status = 1
    return status


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="voxos-eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("suites", nargs="+", type=Path)
    r = sub.add_parser("run")
    r.add_argument("suites", nargs="+", type=Path)
    r.add_argument("--executor", choices=sorted(EXECUTORS), default="oracle")
    r.add_argument("--bench", action="append", choices=["native", "web", "real"])
    r.add_argument("--case", action="append", help="run only these case ids")
    r.add_argument("--native-url", default=DEFAULT_URLS["native"])
    r.add_argument("--web-url", default=DEFAULT_URLS["web"])
    r.add_argument("--ready-timeout", type=float, default=30.0)
    r.add_argument("--out", default=str(REPO / "evals" / "reports"))
    cmp = sub.add_parser("compare", help="did a change lower a suite's gated metrics? (two report dirs or json)")
    cmp.add_argument("before", type=Path)
    cmp.add_argument("after", type=Path)
    cmp.add_argument("--out", type=Path, help="also write the comparison as Markdown here")
    ao = sub.add_parser("app-open", help="S21: does the fast path open the app named? (dry run, every installed app)")
    ao.add_argument("--app", type=Path, default=None, help="VoxOS binary (default build/VoxOS.app)")
    ao.add_argument("--out", type=Path, default=REPO / "evals" / "reports")
    ev = sub.add_parser("everyday", help="S22: fast-path coverage of everyday_100 (dry run)")
    ev.add_argument("--app", type=Path, default=None, help="VoxOS binary (default build/VoxOS.app)")
    ev.add_argument("--out", type=Path, default=REPO / "evals" / "reports")
    vl = sub.add_parser("voice-latency", help="S24: spoken fast-path commands, ack / STT final / done from key-up")
    vl.add_argument("--repeat", type=int, default=2)
    vl.add_argument("--only", action="append", help="phrase id (repeatable)")
    vl.add_argument("--cold", action="store_true", help="a new app + brain per utterance (first-command latency)")
    vl.add_argument("--out", type=Path, default=REPO / "evals" / "reports")
    a = sub.add_parser("audio", help="audio fixtures (gen) and the STT WER report (wer)")
    asub = a.add_subparsers(dest="audio_cmd", required=True)
    ag = asub.add_parser("gen", help="render evals/audio/utterances.yaml with Sarvam TTS (synthetic)")
    ag.add_argument("--voices", help="comma-separated Bulbul speakers (default shubh,priya,rahul)")
    aw = asub.add_parser("wer", help="transcribe every fixture and write a WER/CER report")
    aw.add_argument("--stream", action="store_true", help="realtime WebSocket instead of REST")
    aw.add_argument("--limit", type=int)
    aw.add_argument("--language", default="auto", help="auto | hi-IN | en-IN")
    aw.add_argument("--out", default=str(REPO / "evals" / "reports"))
    aw.add_argument("--folder", default="synthetic", help="synthetic | human | a path with a manifest.json")
    gc = asub.add_parser("gen-commands", help="render a suite's input.audio clips + answer clips (synthetic)")
    gc.add_argument("suite", nargs="?", type=Path, default=REPO / "evals" / "suites" / "hinglish_commands.yaml")
    rec = asub.add_parser("record", help="record human fixtures from the microphone (guided)")
    rec.add_argument("--speaker", required=True, help="a pseudonym, e.g. spk1 (no real names)")
    rec.add_argument("--condition", choices=["quiet", "office"], default="quiet")
    rec.add_argument("--set", dest="which", choices=["utterances", "commands"], default="utterances")
    rec.add_argument("--only", action="append", help="only these keys (e.g. hi-IN-03, cmd-volume)")
    args = p.parse_args(argv)
    if args.cmd == "compare":
        from .compare import compare, report_md

        res = compare(args.before, args.after)
        if args.out:
            args.out.write_text(report_md(res), encoding="utf-8")
        print(report_md(res))
        raise SystemExit(0 if res["ok"] else 1)
    if args.cmd == "voice-latency":
        from . import voice_latency

        sys.exit(voice_latency.main(args.repeat, args.out, args.only, args.cold))
    if args.cmd == "everyday":
        from voxos_brain.ipc.attach import DEFAULT_APP_BINARY

        from . import everyday

        sys.exit(everyday.main(args.app or DEFAULT_APP_BINARY, args.out))
    if args.cmd == "app-open":
        from voxos_brain.ipc.attach import DEFAULT_APP_BINARY

        from . import app_open

        sys.exit(app_open.main(args.app or DEFAULT_APP_BINARY, args.out))
    if args.cmd == "audio":
        from . import audio

        if args.audio_cmd == "gen":
            sys.exit(audio.main_gen(args.voices))
        if args.audio_cmd == "gen-commands":
            sys.exit(audio.main_gen_commands(args.suite))
        if args.audio_cmd == "record":
            from . import record

            sys.exit(0 if record.session(args.speaker, args.condition, args.which, args.only) >= 0 else 1)
        folder = {"synthetic": audio.SYNTH, "human": audio.AUDIO / "human"}.get(args.folder, Path(args.folder))
        sys.exit(audio.main_wer(args.stream, args.limit, Path(args.out), args.language, folder))
    sys.exit(_validate(args.suites) if args.cmd == "validate" else _run(args))
