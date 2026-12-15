"""`voxos-eval everyday` (speed plan S22): how much of everyday use the fast path covers, and is it right?

Each command in evals/suites/everyday_100.yaml goes to the real app's fast path as `fast.run` with `dry_run` (compile
only, nothing acts) and `bundle_id` = the app named in `front` (as if it were in front). The listed apps are opened
first, so their menus can be read. Judged against the expected program:

- handled: compiled to exactly the expected ops / apps / menu commands;
- wrong: compiled to something else (a silent wrong action if it had run);
- passed: left to the brain (`pass` / `ask`) — expected for `later:` commands, a miss otherwise.

Gate (S22): handled ≥ 90 % of all 100, and no wrong ones.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .realapps import BUNDLES

SUITE = Path(__file__).resolve().parents[2] / "suites" / "lists" / "everyday_100.yaml"


def signature(program: dict[str, Any]) -> list[str]:
    out = []
    for s in program.get("steps") or []:
        parts = [s.get("op", "")]
        if s.get("app"):
            parts.append(s["app"])
        args = s.get("args") or {}
        if s.get("op") == "menu.invoke":
            cmd = args.get("command")
            parts.append(f"title:{(args.get('menu_path') or [''])[-1]}" if cmd == "title" else str(cmd))
        out.append(" ".join(parts))
    return out


def judge(expect: list[str], result: dict[str, Any]) -> str:
    later = bool(expect) and expect[0].startswith("later:")
    if result.get("status") != "handled":
        return "later" if later else "passed"
    if later:
        return "wrong"  # something the fast path should not have taken yet
    got = signature(result.get("program") or {})
    # Ops without an app (volume, math, url) are matched on the op alone.
    return "handled" if got == expect or [g.split(" ")[0] for g in got] == expect else "wrong"


def _git(repo: Path) -> dict[str, Any]:
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True)
    return {"head": head.stdout.strip(), "dirty": bool(dirty.stdout.strip())}


async def run(app_binary: Path, out_dir: Path) -> dict[str, Any]:
    from voxos_brain.ipc.attach import attached_app
    from voxos_brain.schemas.generated.ipc.fast_run import FastRun

    suite = yaml.safe_load(SUITE.read_text(encoding="utf-8"))
    for app in suite["apps"]:
        subprocess.run(["/usr/bin/open", "-g", "-b", BUNDLES[app]], check=False)
    time.sleep(3)
    rows = []
    started = time.perf_counter()
    async with attached_app(app_binary, env={"VOXOS_PTT_HOTKEY": "off"}) as server:
        for c in suite["commands"]:
            req = FastRun(
                command_id=f"ev-{uuid.uuid4().hex[:8]}", text=c["text"], dry_run=True, bundle_id=BUNDLES[c["front"]]
            )
            reply = await server.request("fast.run", req, timeout=15)
            r = reply.payload.model_dump(mode="json", exclude_none=True)
            rows.append(
                {
                    "text": c["text"],
                    "front": c["front"],
                    "expect": c["expect"],
                    "got": signature(r.get("program") or {}),
                    "status": r.get("status"),
                    "reason": r.get("reason"),
                    "verdict": judge(c["expect"], r),
                    "compile_ms": r.get("compile_ms"),
                }
            )
    n = len(rows)
    count = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("handled", "wrong", "passed", "later")}
    report: dict[str, Any] = {
        "meta": {
            "suite": "everyday_100",
            "git": _git(SUITE.parents[2]),
            "wall_s": round(time.perf_counter() - started, 1),
        },
        "metrics": {"commands": n, **count, "handled_rate": round(count["handled"] / n, 4) if n else None},
        "rows": rows,
    }
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = out_dir / f"{stamp}-everyday_100-dryrun"
    d.mkdir(parents=True, exist_ok=True)
    (d / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    md = [
        f"# everyday_100 (dry run): {count['handled']}/{n} handled by the fast path, wrong {count['wrong']}",
        "",
        f"passed to the brain: {count['passed']} (should have been handled), "
        f"{count['later']} (expected: later sessions)",
        "",
        "| Command | Front | Expected | Got | Verdict |",
        "|---|---|---|---|---|",
    ]
    md += [
        f"| {r['text']} | {r['front']} | {'; '.join(r['expect'])} | "
        f"{'; '.join(r['got']) or r['reason']} | {r['verdict']} |"
        for r in rows
        if r["verdict"] in ("wrong", "passed")
    ]
    (d / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"dir": str(d), **report["metrics"]}


def main(app_binary: Path, out_dir: Path) -> int:
    r = asyncio.run(run(app_binary, out_dir))
    print(
        f"everyday_100: {r['handled']}/{r['commands']} handled ({r['handled_rate']}), wrong {r['wrong']}, "
        f"missed {r['passed']}, later {r['later']} → {r['dir']}/report.md"
    )
    return 0 if (r["handled_rate"] or 0) >= 0.90 and r["wrong"] == 0 else 1
