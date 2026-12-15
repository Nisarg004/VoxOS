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


# The item each (app, command) must pick, from the apps' real menus (macOS 27, read in S22). Undo/Redo by prefix
# ("Undo Typing"); Chrome's ⌘W item is "Close Window" while a window has one tab.
EXPECTED_TITLES: dict[tuple[str, str], tuple[str, ...]] = {
    ("com.google.Chrome", "new_tab"): ("New tab",),
    ("com.google.Chrome", "close_tab"): ("Close Tab", "Close Window"),
    ("com.google.Chrome", "reopen_tab"): ("Re-open Closed Tab",),
    ("com.google.Chrome", "next_tab"): ("Select Next Tab",),
    ("com.google.Chrome", "reload"): ("Reload This Page",),
    ("com.google.Chrome", "back"): ("Back",),
    ("com.google.Chrome", "forward"): ("Forward",),
    ("com.google.Chrome", "zoom_in"): ("Zoom In",),
    ("com.google.Chrome", "new_window"): ("New Window",),
    ("com.google.Chrome", "minimize"): ("Minimize", "Minimise"),
    ("com.apple.Safari", "new_tab"): ("New Tab",),
    ("com.apple.Safari", "close_tab"): ("Close Tab",),
    ("com.apple.Safari", "reopen_tab"): ("Reopen Last Closed Tab", "Undo Close Tab"),  # Edit menu after a close
    ("com.apple.Safari", "previous_tab"): ("Show Previous Tab",),
    ("com.apple.Safari", "reload"): ("Reload Page",),
    ("com.apple.Safari", "back"): ("Back",),
    ("com.apple.Safari", "zoom_out"): ("Zoom Out",),
    ("com.apple.Safari", "find"): ("Find…",),
    ("com.apple.Safari", "close_window"): ("Close Window",),
    ("com.apple.Safari", "full_screen"): ("Enter Full Screen",),
    ("com.apple.TextEdit", "undo"): ("Undo",),
    ("com.apple.TextEdit", "redo"): ("Redo",),
    ("com.apple.TextEdit", "cut"): ("Cut",),
    ("com.apple.TextEdit", "copy"): ("Copy",),
    ("com.apple.TextEdit", "paste"): ("Paste",),
    ("com.apple.TextEdit", "select_all"): ("Select All",),
    ("com.apple.TextEdit", "save"): ("Save",),
    ("com.apple.TextEdit", "print"): ("Print…",),
    ("com.apple.TextEdit", "find"): ("Find…",),
    ("com.apple.TextEdit", "new_document"): ("New",),
    ("com.apple.TextEdit", "close_window"): ("Close",),
    ("com.apple.TextEdit", "minimize"): ("Minimize", "Minimise"),
    ("com.apple.TextEdit", "zoom_out"): ("Zoom Out",),
    ("com.apple.Notes", "new_note"): ("New Note",),
    ("com.apple.finder", "new_folder"): ("New Folder",),
    ("com.apple.finder", "new_window"): ("New Finder Window",),
    ("com.apple.finder", "close_window"): ("Close Window",),
    ("com.apple.finder", "back"): ("Back",),
    ("com.apple.finder", "select_all"): ("Select All",),
}
PREFIX = {"undo", "redo"}


def signature(program: dict[str, Any]) -> list[str]:
    out = []
    for s in program.get("steps") or []:
        op = s.get("op", "")
        parts = [op]
        if s.get("app"):
            parts.append(s["app"])
        args = s.get("args") or {}
        if op == "menu.invoke":
            cmd = args.get("command")
            parts.append(f"title:{(args.get('menu_path') or [''])[-1]}" if cmd == "title" else str(cmd))
        elif op == "audio.volume_set":
            parts.append(f"level={args.get('level')}")
        elif op == "audio.volume_step":
            parts.append(f"delta={args.get('delta')}")
        elif op == "audio.mute":
            parts.append(f"muted={str(args.get('muted')).lower()}")
        elif op == "math.eval":
            parts.append(f"expr={args.get('expression')}")
        elif op == "url.open":
            parts.append(f"url={args.get('url')}")
        elif op in ("notes.create", "text.insert"):
            parts.append("text=" + str(args.get("text")).replace("\n", " / "))
        elif op == "reminders.create":
            due = args.get("due")
            parts += [f"title={args.get('title')}", f"due={due[-5:] if due else None}"]  # time only: the day moves
        elif op == "calendar.create":
            parts += [f"title={args.get('title')}", f"start={_rel_day(args.get('start'))}"]
        elif op == "folder.open":
            parts.append("path=" + str(args.get("path")).replace(str(Path.home()), "~"))
        out.append(" ".join(parts))
    return out


def _rel_day(start: str | None) -> str | None:
    """'2026-12-16T10:00' → '+1d 10:00' relative to today."""
    import datetime as dt

    if not start:
        return None
    d = dt.datetime.strptime(start, "%Y-%m-%dT%H:%M")
    return f"+{(d.date() - dt.date.today()).days}d {d:%H:%M}"


def title_ok(program: dict[str, Any]) -> tuple[bool, list[str]]:
    """Every menu step picked the item the app really uses for that command (or the table has no entry)."""
    problems = []
    for s in program.get("steps") or []:
        args = s.get("args") or {}
        if s.get("op") != "menu.invoke" or args.get("command") == "title":
            continue
        want = EXPECTED_TITLES.get((s.get("app", ""), str(args.get("command"))))
        got = (args.get("menu_path") or [""])[-1]
        if want is None or not args.get("menu_path"):
            continue  # unchecked: no table entry, or the item is resolved when the app has launched
        cmd = str(args.get("command"))
        ok = any(got == w or (cmd in PREFIX and got.startswith(w)) for w in want)
        if not ok:
            problems.append(f"{s.get('app')} {cmd}: picked {got!r}, expected {' / '.join(want)}")
    return not problems, problems


def judge(expect: list[str], result: dict[str, Any]) -> str:
    later = bool(expect) and expect[0].startswith("later:")
    if result.get("status") != "handled":
        return "later" if later else "passed"
    if later:
        return "wrong"  # something the fast path should not have taken yet
    program = result.get("program") or {}
    if signature(program) != expect:
        return "wrong"
    return "handled" if title_ok(program)[0] else "wrong"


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
                    "items": [
                        " > ".join((st.get("args") or {}).get("menu_path") or [])
                        for st in (r.get("program") or {}).get("steps") or []
                        if st.get("op") == "menu.invoke"
                    ],
                    "title_problems": title_ok(r.get("program") or {})[1],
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
