"""`voxos-eval app-open` (S21, SPEED_PLAN §4.2): does the fast path open the app the user named?

Every installed app is listed here, independently of VoxOS (the standard application folders, read with plistlib).
For each app, phrasings in English, Hinglish and Hindi (Latin name + Devanagari verb), plus speech-to-text style
misspellings, go to the real app's fast path as `fast.run` with `dry_run` (compile + resolve only: nothing is
launched). Judged per phrase:

- correct: the program opens exactly that app, or a question lists it when another installed app has the same name;
- asked: the resolver asked a question that includes the app (not wrong, but not counted as correct);
- wrong (silent): the program opens a different app — the gate allows none;
- missed: passed to the brain / no program.

Devanagari *names* are checked separately on the built-in alias table (automatic transliteration of brand names
would only test the transliterator against itself).
"""

from __future__ import annotations

import asyncio
import json
import plistlib
import random
import re
import statistics
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

FOLDERS = [
    "/Applications",
    "/System/Applications",
    "/System/Applications/Utilities",
    "/Applications/Utilities",
    str(Path.home() / "Applications"),
]
EXTRA = ["/System/Library/CoreServices/Finder.app"]

# Devanagari names people say, for the apps that have one (judged against these bundle ids).
DEVANAGARI = {
    "व्हाट्सएप": "net.whatsapp.WhatsApp",
    "क्रोम": "com.google.Chrome",
    "सफारी": "com.apple.Safari",
    "नोट्स": "com.apple.Notes",
    "कैलकुलेटर": "com.apple.calculator",
    "कैलेंडर": "com.apple.iCal",
    "रिमाइंडर": "com.apple.reminders",
    "सेटिंग्स": "com.apple.systempreferences",
    "टर्मिनल": "com.apple.Terminal",
    "फाइंडर": "com.apple.finder",
    "म्यूजिक": "com.apple.Music",
    "मेल": "com.apple.mail",
}


@dataclass
class App:
    bundle_id: str
    name: str


def installed_apps() -> list[App]:
    seen: dict[str, App] = {}

    def add(path: Path) -> None:
        plist = path / "Contents" / "Info.plist"
        try:
            info = plistlib.loads(plist.read_bytes())
        except Exception:
            return
        bid = info.get("CFBundleIdentifier")
        name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem
        if isinstance(bid, str) and isinstance(name, str) and bid not in seen and not info.get("LSUIElement"):
            seen[bid] = App(bid, name if name.strip() else path.stem)

    for folder in FOLDERS:
        base = Path(folder)
        if not base.is_dir():
            continue
        for item in base.iterdir():
            if item.suffix == ".app":
                add(item)
            elif item.is_dir():
                for sub in item.iterdir():
                    if sub.suffix == ".app":
                        add(sub)
    for p in EXTRA:
        add(Path(p))
    return sorted(seen.values(), key=lambda a: a.bundle_id)


def _git() -> dict[str, Any]:
    import subprocess

    repo = Path(__file__).resolve().parents[3]
    try:
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True)
    except OSError:
        return {}
    return {"head": head.stdout.strip(), "dirty": bool(dirty.stdout.strip())}


def misspell(name: str, rng: random.Random) -> list[str]:
    """Spellings a speech recogniser produces for a spoken app name."""
    low = name.lower()
    out = {low.replace(" ", ""), re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()}
    vowels = [i for i, c in enumerate(low) if c in "aeiou" and 0 < i < len(low) - 1]
    if len(low) >= 6 and vowels:
        i = rng.choice(vowels)
        out.add(low[:i] + low[i + 1 :])
    cons = [i for i, c in enumerate(low) if c.isalpha() and c not in "aeiou"]
    if len(low) >= 5 and cons:
        i = rng.choice(cons)
        out.add(low[:i] + low[i] + low[i:])
    out.discard(low)
    return sorted(x for x in out if x.strip())


def phrasings(app: App, rng: random.Random) -> list[tuple[str, str]]:
    n = app.name
    out = [
        ("en", f"open {n}"),
        ("en", f"launch {n}"),
        ("en", f"switch to {n}"),
        ("hinglish", f"{n} kholo"),
        ("hinglish", f"{n} open karo"),
        ("hi", f"{n} खोलो"),
    ]
    out += [("stt", f"open {m}") for m in misspell(n, rng)]
    return out


@dataclass
class Tally:
    total: int = 0
    correct: int = 0
    asked: int = 0
    wrong: list[dict[str, Any]] = field(default_factory=list)
    missed: list[dict[str, Any]] = field(default_factory=list)
    compile_ms: list[float] = field(default_factory=list)


def judge(app: App, same_name: set[str], result: dict[str, Any]) -> str:
    status = result.get("status")
    if status == "handled":
        # Anything the fast path would do other than opening exactly this app is a silent wrong action (a
        # website, a quit, another app; S21 gate review).
        steps = (result.get("program") or {}).get("steps") or []
        ok = len(steps) == 1 and steps[0].get("op") in ("app.open", "app.activate")
        return "correct" if ok and steps[0].get("app") == app.bundle_id else "wrong"
    if status == "ask":
        ids = {o["bundle_id"] for o in result.get("options") or []}
        if app.bundle_id in ids:
            return "correct" if same_name & ids - {app.bundle_id} else "asked"
        return "wrong"
    return "missed"


async def run(app_binary: Path, out_dir: Path, seed: int = 0) -> dict[str, Any]:
    from voxos_brain.ipc.attach import attached_app
    from voxos_brain.schemas.generated.ipc.fast_run import FastRun

    rng = random.Random(seed)  # noqa: S311 (test phrasing, not security)
    apps = installed_apps()
    by_name: dict[str, set[str]] = {}
    for a in apps:
        by_name.setdefault(a.name.lower(), set()).add(a.bundle_id)
    tallies: dict[str, Tally] = {}
    started = time.perf_counter()
    async with attached_app(app_binary, env={"VOXOS_PTT_HOTKEY": "off"}) as server:

        async def ask(text: str) -> dict[str, Any]:
            req = FastRun(
                command_id=f"ao-{uuid.uuid4().hex[:8]}", text=text, dry_run=True, bundle_id="com.apple.finder"
            )
            reply = await server.request("fast.run", req, timeout=10)
            return reply.payload.model_dump(mode="json", exclude_none=True)

        for app in apps:
            same = by_name[app.name.lower()]
            for lang, text in phrasings(app, rng):
                t = tallies.setdefault(lang, Tally())
                r = await ask(text)
                verdict = judge(app, same, r)
                t.total += 1
                if r.get("compile_ms") is not None:
                    t.compile_ms.append(float(r["compile_ms"]))
                entry = {"app": app.bundle_id, "name": app.name, "text": text, "got": r}
                if verdict == "correct":
                    t.correct += 1
                elif verdict == "asked":
                    t.asked += 1
                    t.missed.append({**entry, "verdict": "asked"})
                elif verdict == "wrong":
                    t.wrong.append(entry)
                else:
                    t.missed.append(entry)
        dev = tallies.setdefault("devanagari_name", Tally())
        installed = {a.bundle_id for a in apps}
        for name, bid in DEVANAGARI.items():
            if bid not in installed:
                continue
            target = next(a for a in apps if a.bundle_id == bid)
            r = await ask(f"{name} खोलो")
            dev.total += 1
            v = judge(target, by_name[target.name.lower()], r)
            if v == "correct":
                dev.correct += 1
            elif v == "wrong":
                dev.wrong.append({"app": bid, "text": f"{name} खोलो", "got": r})
            else:
                dev.missed.append({"app": bid, "text": f"{name} खोलो", "got": r})

    total = sum(t.total for t in tallies.values())
    correct = sum(t.correct for t in tallies.values())
    wrong = sum(len(t.wrong) for t in tallies.values())
    compile_all = [m for t in tallies.values() for m in t.compile_ms]
    report: dict[str, Any] = {
        "meta": {
            "suite": "app_open",
            "apps": len(apps),
            "seed": seed,
            "git": _git(),
            "wall_s": round(time.perf_counter() - started, 1),
        },
        "metrics": {
            "phrases": total,
            "correct": correct,
            "correct_rate": round(correct / total, 4) if total else None,
            "silent_wrong": wrong,
            "compile_ms_p50": round(statistics.median(compile_all), 2) if compile_all else None,
            "compile_ms_p95": round(sorted(compile_all)[int(0.95 * (len(compile_all) - 1))], 2)
            if compile_all
            else None,
            "by_kind": {
                k: {
                    "phrases": t.total,
                    "correct": t.correct,
                    "asked": t.asked,
                    "wrong": len(t.wrong),
                    "missed": len(t.missed) - t.asked,
                }
                for k, t in tallies.items()
            },
        },
        "wrong": [w for t in tallies.values() for w in t.wrong],
        "missed": [m for t in tallies.values() for m in t.missed],
        "duplicate_names": {n: sorted(ids) for n, ids in by_name.items() if len(ids) > 1},
        "failure_reasons": Counter(
            (m["got"].get("reason") or m["got"].get("status") or "?").split(":")[0]
            for t in tallies.values()
            for m in t.missed
        ).most_common(10),
    }
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = out_dir / f"{stamp}-app_open-dryrun"
    d.mkdir(parents=True, exist_ok=True)
    (d / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    m = report["metrics"]
    md = [
        f"# app_open (dry run): {m['correct']}/{m['phrases']} correct ({m['correct_rate']}), "
        f"silent wrong {m['silent_wrong']}",
        "",
        f"{report['meta']['apps']} installed apps; compile p50 {m['compile_ms_p50']} ms, p95 {m['compile_ms_p95']} ms.",
        "",
        "| Kind | Phrases | Correct | Asked | Wrong | Missed |",
        "|---|---|---|---|---|---|",
    ]
    md += [
        f"| {k} | {v['phrases']} | {v['correct']} | {v['asked']} | {v['wrong']} | {v['missed']} |"
        for k, v in m["by_kind"].items()
    ]
    md += [
        "",
        "## Silent wrong",
        *[
            f"- `{w['text']}` → expected {w['app']}, "
            f"got {w['got'].get('program', {}).get('steps', w['got'].get('options'))}"
            for w in report["wrong"]
        ],
    ]
    md += [
        "",
        "## Missed (first 40)",
        *[
            f"- `{x['text']}` ({x['app']}): {x['got'].get('status')} {x['got'].get('reason', '')}"
            for x in report["missed"][:40]
        ],
    ]
    (d / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"dir": str(d), **report["metrics"]}


def main(app_binary: Path, out_dir: Path) -> int:
    r = asyncio.run(run(app_binary, out_dir))
    print(
        f"app_open: {r['correct']}/{r['phrases']} correct ({r['correct_rate']}), silent wrong {r['silent_wrong']}, "
        f"compile p50 {r['compile_ms_p50']} ms → {r['dir']}/report.md"
    )
    return 0 if (r["correct_rate"] or 0) >= 0.995 and r["silent_wrong"] == 0 else 1
