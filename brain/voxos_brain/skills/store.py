"""Skill library (ADR-0016 §6): one JSON file per version, `<support>/skills/<slug>/v<N>.json`.

Every file is validated by the generated `Skill` model on read and write, written atomically with mode 0600.
Old versions are kept (rollback; self-healing adds versions with `healed_from`). Matching a command to skills
is by words until embeddings arrive (ADR-0007).
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.skill import SkillStatus

_VERSION_FILE = re.compile(r"^v(\d+)\.json$")
_WORD = re.compile(r"[a-z0-9ऀ-ॿ]+")
STOP_WORDS = frozenset(
    "a an the to of for in on and or with my me please this that it is do "
    "karo kar ka ki ke ko se mein".split()
)


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in STOP_WORDS and len(w) > 1}


class SkillStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def _dir(self, slug: str) -> Path:
        if not re.fullmatch(r"[a-z0-9_]+", slug):
            raise ValueError(f"bad skill slug {slug!r}")
        return self.root / slug

    def _write(self, path: Path, skill: Skill) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(skill.model_dump_json(indent=2, exclude_none=True))
        os.replace(tmp, path)

    def unique_slug(self, base: str) -> str:
        slug, n = base, 1
        while self._dir(slug).exists():
            n += 1
            slug = f"{base}_{n}"
        return slug

    def versions(self, slug: str) -> list[Skill]:
        d = self._dir(slug)
        if not d.is_dir():
            return []
        found: list[tuple[int, Path]] = []
        for p in d.iterdir():
            m = _VERSION_FILE.match(p.name)
            if m:
                found.append((int(m.group(1)), p))
        return [Skill.model_validate_json(p.read_text(encoding="utf-8")) for _, p in sorted(found)]

    def get(self, slug: str, version: int | None = None) -> Skill | None:
        vs = self.versions(slug)
        if version is not None:
            return next((s for s in vs if s.version == version), None)
        return vs[-1] if vs else None

    def add(self, skill: Skill) -> Skill:
        """A new version (or a new skill): fails if that version exists."""
        with self._lock:
            path = self._dir(skill.skill) / f"v{skill.version}.json"
            if path.exists():
                raise FileExistsError(f"{skill.skill} v{skill.version} exists")
            self._write(path, skill)
        return skill

    def update(self, skill: Skill) -> Skill:
        """Rewrites an existing version (status, stats)."""
        with self._lock:
            path = self._dir(skill.skill) / f"v{skill.version}.json"
            if not path.exists():
                raise FileNotFoundError(f"{skill.skill} v{skill.version}")
            self._write(path, skill)
        return skill

    def set_status(self, slug: str, version: int, status: SkillStatus) -> Skill:
        s = self.get(slug, version)
        if s is None:
            raise FileNotFoundError(f"{slug} v{version}")
        return self.update(s.model_copy(update={"status": status}))

    def all(self) -> list[Skill]:
        """The newest version of every skill."""
        if not self.root.is_dir():
            return []
        out: list[Skill] = []
        for d in sorted(self.root.iterdir()):
            if d.is_dir():
                latest = self.get(d.name)
                if latest is not None:
                    out.append(latest)
        return out

    def active(self, slug: str) -> Skill | None:
        """The newest active version (S14 adds bandit selection among active versions)."""
        return next((s for s in reversed(self.versions(slug)) if s.status == SkillStatus.active), None)

    def match(
        self, text: str, *, bundle_id: str | None = None, min_score: float = 0.5
    ) -> list[tuple[Skill, float]]:
        """Active skills whose title or name share words with `text`, best first. Score = the share of the
        skill's title words found in the text."""
        words = _words(text)
        out: list[tuple[Skill, float]] = []
        for latest in self.all():
            s = self.active(latest.skill)
            if s is None or (bundle_id is not None and s.app.bundle_id != bundle_id):
                continue
            title_words = _words(f"{s.title or ''} {s.skill.replace('_', ' ')}")
            if not title_words:
                continue
            score = len(title_words & words) / len(title_words)
            if score >= min_score:
                out.append((s, round(score, 3)))
        return sorted(out, key=lambda x: x[1], reverse=True)
