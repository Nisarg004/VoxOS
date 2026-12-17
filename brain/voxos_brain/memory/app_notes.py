"""Per-app notes (ADR-0031, MIGRATE §4 P1): the user's own instructions for one app.

"In Mail, sign emails with 'Best, Asha'" reaches the planner only while Mail is the task's app, never in
another app. Notes are the user's words, kept in one owner-only JSON file (`<support>/app_notes.json`,
0600), capped so they can't crowd the prompt, and flattened to one plain line each so they can't pass for
prompt structure. They never change the safety rules: the planner prompt says so, and every step still goes
through the gates and the guard. Keys are bundle ids (`com.apple.mail`) or app names ("Mail"), matched
without case.

    python -m voxos_brain notes add com.apple.mail "Sign emails with 'Best, Asha'"
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

MAX_APPS = 10
MAX_NOTES = 5
MAX_CHARS = 200

# Sequences that could read as prompt structure: code fences, chat-template tokens, role or section tags,
# heading or quote markers, separator runs (same idea as Freefall's `plain_note`, MIT).
_MARKERS = re.compile(
    r"`{3,}|~{3,}|<!--.*?-->|<\|[^|<>]*\|>|</?\s*[a-z_]+\b[^>]*>|\[/?INST\]|<<\s*/?\s*SYS\s*>>|^[#>\s]+|"
    r"[-=_*]{3,}|&(?:lt|gt|amp|#\d+|#x[0-9a-f]+);|\b(?:system|assistant|human|user|developer)\s*:",
    re.IGNORECASE,
)
# Whatever is left of tag syntax: notes are plain words, so angle brackets never survive.
_ANGLES = re.compile(r"[<>]")


class NotesError(ValueError):
    pass


def plain(text: str) -> str:
    """One plain line: no newlines, no tags or markers, at most MAX_CHARS."""
    out = " ".join(str(text).split())
    while True:
        cleaned = " ".join(_ANGLES.sub(" ", _MARKERS.sub(" ", out)).split())
        if cleaned == out:
            break
        out = cleaned
    return out[:MAX_CHARS]


class AppNotes:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, list[str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(k).lower(): [plain(n) for n in v if isinstance(n, str) and plain(n)][:MAX_NOTES]
            for k, v in raw.items()
            if isinstance(v, list)
        }

    def _save(self, notes: dict[str, list[str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in notes.items() if v}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        self.path.chmod(0o600)

    def add(self, app: str, text: str) -> list[str]:
        key = plain(app).lower()
        note = plain(text)
        if not key or not note:
            raise NotesError("an app and a note are needed")
        notes = self.load()
        if key not in notes and len(notes) >= MAX_APPS:
            raise NotesError(f"notes for at most {MAX_APPS} apps; remove one first")
        current = notes.get(key, [])
        if len(current) >= MAX_NOTES:
            raise NotesError(f"at most {MAX_NOTES} notes per app; remove one first")
        notes[key] = [*current, note]
        self._save(notes)
        return notes[key]

    def remove(self, app: str, index: int | None = None) -> int:
        """Removes one note (1-based) or all of an app's notes. Returns how many were removed."""
        key = plain(app).lower()
        notes = self.load()
        current = notes.get(key, [])
        if index is None:
            removed = len(current)
            notes.pop(key, None)
        else:
            if not 1 <= index <= len(current):
                raise NotesError(f"{app} has no note {index}")
            current.pop(index - 1)
            notes[key] = current
            removed = 1
        self._save(notes)
        return removed

    def clear(self) -> None:
        self._save({})

    def for_app(self, bundle_id: str | None, name: str | None = None) -> list[str]:
        """The notes for the task's app: by bundle id, or by its name."""
        notes = self.load()
        keys = [k.lower() for k in (bundle_id, name) if k]
        out: list[str] = []
        for k in keys:
            for n in notes.get(k, []):
                if n not in out:
                    out.append(n)
        return out[:MAX_NOTES]
