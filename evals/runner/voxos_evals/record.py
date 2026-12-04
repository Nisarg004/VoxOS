"""Human audio fixtures (PRD §10.3): a guided recording session.

    voxos-eval audio record --speaker spk1 [--condition quiet|office] [--set utterances|commands] [--only KEY ...]

Shows each text, records it from the Mac's microphone (build/voxos-record, built from scripts/record_wav.swift),
and saves evals/audio/human/<speaker>/<key>-<speaker>-<condition>.wav plus a manifest in the same format as
the synthetic one, so `voxos-eval audio wer --folder human` measures it. Use a pseudonym for --speaker (no
real names: the files are people's voices; they stay out of git). Already recorded texts are skipped, so a
session can stop and continue later.

Keys: Enter starts, Enter stops; then Enter keeps it, r records again, p plays it back, s skips, q quits.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .audio import AUDIO, REPO, _texts

HUMAN = AUDIO / "human"
RECORDER = REPO / "build" / "voxos-record"
SOURCE = REPO / "scripts" / "record_wav.swift"
_SPEAKER = re.compile(r"^[a-z0-9_-]{2,24}$")

Recorder = Callable[[Path], float]  # records into the path, returns seconds
Ask = Callable[[str], str]


def ensure_recorder() -> Path:
    if not RECORDER.exists() or RECORDER.stat().st_mtime < SOURCE.stat().st_mtime:
        RECORDER.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["swiftc", "-O", "-o", str(RECORDER), str(SOURCE)], check=True)
    return RECORDER


def mic_recorder(path: Path, max_seconds: float = 15.0) -> float:
    proc = subprocess.Popen(
        [str(ensure_recorder()), str(path), str(max_seconds)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None
    line = proc.stdout.readline().strip()
    if line != "REC":
        proc.kill()
        raise RuntimeError(f"recorder did not start: {line!r}")
    print("   ● recording… (Enter to stop)", flush=True)
    input()
    out, _ = proc.communicate("\n", timeout=10)
    m = re.search(r"SAVED ([\d.]+)", out)
    if proc.returncode != 0 or m is None:
        raise RuntimeError(f"recorder failed ({proc.returncode}): {out.strip()}")
    return float(m.group(1))


def texts_for(which: str) -> list[dict[str, str]]:
    if which == "utterances":
        return _texts()
    from .models import load_suite

    suite = load_suite(REPO / "evals" / "suites" / "hinglish_commands.yaml")
    seen: dict[str, dict[str, str]] = {}
    for c in suite.cases:
        fam = c.id.rsplit(".", 1)[0].removeprefix("native.")
        if c.input.text and fam not in seen:
            seen[fam] = {"key": f"cmd-{fam}", "language": c.language, "text": c.input.text, "reference": c.input.text}
    return list(seen.values())


def _load(manifest: Path) -> dict[str, Any]:
    if manifest.exists():
        data: dict[str, Any] = json.loads(manifest.read_text(encoding="utf-8"))
        return data
    return {"items": []}


def session(
    speaker: str,
    condition: str = "quiet",
    which: str = "utterances",
    only: list[str] | None = None,
    *,
    folder: Path = HUMAN,
    record: Recorder = mic_recorder,
    ask: Ask = input,
    play: Callable[[Path], None] | None = None,
) -> int:
    """Runs a recording session. Returns the number of clips saved."""
    if not _SPEAKER.match(speaker):
        raise ValueError("speaker: 2-24 chars of a-z 0-9 _ - (a pseudonym, not a real name)")
    if condition not in ("quiet", "office"):
        raise ValueError("condition: quiet | office")
    out_dir = folder / speaker
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    manifest = _load(manifest_path)
    done = {it["id"] for it in manifest["items"]}
    todo = [t for t in texts_for(which) if not only or t["key"] in only]
    saved = 0
    player: Callable[[Path], None] = play or _afplay
    for n, t in enumerate(todo, 1):
        cid = f"{t['key']}-{speaker}-{condition}"
        if cid in done:
            continue
        rel = f"{speaker}/{cid}.wav"
        path = folder / rel
        print(f"\n[{n}/{len(todo)}] ({t['language']}) say:\n\n    {t['text']}\n")
        outcome = _one(path, record, ask, player)
        if outcome == "keep":
            manifest["items"].append(
                {
                    "id": cid,
                    "key": t["key"],
                    "language": t["language"],
                    "text": t["text"],
                    "reference": t["reference"],
                    "voice": speaker,
                    "condition": condition,
                    "file": rel,
                    "source": "human",
                }
            )
            manifest["updated"] = datetime.now().isoformat(timespec="seconds")
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
            saved += 1
        elif outcome == "quit":
            break
    print(f"\nsaved {saved} clips → {manifest_path}", file=sys.stderr)
    return saved


def _afplay(path: Path) -> None:
    subprocess.run(["afplay", str(path)], check=False)


def _one(path: Path, record: Recorder, ask: Ask, play: Callable[[Path], None]) -> str:
    """keep | skip | quit."""
    while True:
        first = ask("   Enter to start (s skip, q quit): ").strip().lower()
        if first in ("s", "q"):
            return "skip" if first == "s" else "quit"
        secs = record(path)
        choice = ask(f"   {secs:.1f} s. Enter keep, r redo, p play, s skip, q quit: ").strip().lower()
        while choice == "p":
            play(path)
            choice = ask("   Enter keep, r redo, s skip, q quit: ").strip().lower()
        if choice == "r":
            continue
        if choice in ("s", "q"):
            path.unlink(missing_ok=True)
            return "skip" if choice == "s" else "quit"
        return "keep"
