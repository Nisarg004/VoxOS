"""Memory: contacts, clients, apps and learned phrases (PRD §5.5 entity matching, §9.2, ADR-0020).

`<support>/memory.db` (0600, local only). Two things are kept:

- **entities**: a name, a kind (contact / client / app / other), aliases and a few attributes;
- **phrases**: what the user calls an entity, learned from **confirmed choices**. When VoxOS had to ask
  ("Which Rahul: Rahul Mehta or Rahul Shah?") and the user picked one, the phrase the options shared ("Rahul")
  counts one pick for that entity. After `LEARN_AFTER` picks (2, PRD §9.2) with no other entity picked as
  often, the phrase is **learned**: the next command saying "Rahul" is matched to Rahul Mehta, and the planner
  is told so (it doesn't have to ask again). A different pick later counts against it.

`match()` finds entity mentions in a command: exact names and aliases (case- and accent-insensitive), learned
phrases, the Roman form of Devanagari text (the normalizer's transliteration), and close spellings. A phrase
that fits two entities equally is reported as ambiguous, never guessed. What reaches the cloud planner goes
through the prompt Vault like everything else (emails, phones become placeholders).
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from voxos_brain.brain.normalizer import transliterate

Kind = Literal["contact", "client", "app", "other"]
LEARN_AFTER = 2
FUZZY = 0.88
MAX_NGRAM = 4
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# Words that never make a phrase on their own (a shared "the" is not an ambiguous name).
_STOP = frozenset(
    "a an the to for of in on and or with my me please open set add send call mail email to ko ka ki ke "
    "se me mein par aur ya hai karo kholo bhejo".split()
)

_DDL = """
CREATE TABLE IF NOT EXISTS entities (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    name       TEXT NOT NULL,
    aliases    TEXT NOT NULL DEFAULT '[]',
    attrs      TEXT NOT NULL DEFAULT '{}',
    origin     TEXT NOT NULL DEFAULT 'user',   -- user (added by the user) | learned (from a choice)
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    UNIQUE (kind, name)
);
CREATE TABLE IF NOT EXISTS phrases (
    phrase     TEXT NOT NULL,                  -- normalized
    entity_id  INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    picks      INTEGER NOT NULL DEFAULT 0,
    last_ms    INTEGER NOT NULL,
    PRIMARY KEY (phrase, entity_id)
);
"""


def _name_shaped(label: str, after: int) -> bool:
    """The words after the shared phrase look like a name: capitalised (or in a script without case)."""
    rest = unicodedata.normalize("NFC", label).split()[after:]
    return bool(rest) and all(w[0].isupper() or not w[0].isascii() for w in rest if w[0].isalpha())


def norm(text: str) -> str:
    """Case-, accent- and punctuation-insensitive form; Devanagari becomes its Roman reading."""
    t = unicodedata.normalize("NFKC", text)
    if _DEVANAGARI.search(t):
        t = transliterate(t)
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c)).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s@.]", " ", t)).strip().strip(".")


def _tokens(text: str) -> list[str]:
    return norm(text).split()


@dataclass(frozen=True)
class Entity:
    id: int
    kind: str
    name: str
    aliases: list[str] = field(default_factory=list)
    attrs: dict[str, Any] = field(default_factory=dict)
    origin: str = "user"


@dataclass(frozen=True)
class Phrase:
    phrase: str
    entity: Entity
    picks: int
    learned: bool


@dataclass(frozen=True)
class Match:
    mention: str  # the words of the command
    entity: Entity | None  # None when ambiguous
    how: Literal["name", "alias", "learned", "fuzzy"]
    candidates: tuple[Entity, ...] = ()  # when ambiguous: the entities it could be

    @property
    def ambiguous(self) -> bool:
        return self.entity is None

    def line(self) -> str:
        """One line for the planner's <memory> section."""
        if self.entity is None:
            names = " or ".join(e.name for e in self.candidates)
            return f"'{self.mention}' could be {names}: ask which one."
        e = self.entity
        extra = ", ".join(f"{k}: {v}" for k, v in sorted(e.attrs.items()) if isinstance(v, str | int | float))
        why = {"learned": "the user chose it before", "fuzzy": "close spelling", "alias": "alias"}.get(
            self.how
        )
        return (
            f"'{self.mention}' = {e.name} ({e.kind}"
            + (f"; {extra}" if extra else "")
            + ")"
            + (f" [{why}]" if why else "")
        )


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(_DDL)
        path.chmod(0o600)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ entities
    @staticmethod
    def _entity(r: sqlite3.Row) -> Entity:
        return Entity(
            r["id"], r["kind"], r["name"], json.loads(r["aliases"]), json.loads(r["attrs"]), r["origin"]
        )

    def add(
        self,
        name: str,
        kind: Kind = "other",
        *,
        aliases: Sequence[str] = (),
        attrs: dict[str, Any] | None = None,
        origin: Literal["user", "learned"] = "user",
    ) -> Entity:
        """Add an entity, or merge aliases/attributes into the one with this kind and name."""
        name = " ".join(unicodedata.normalize("NFC", name).split())
        if not name:
            raise ValueError("empty name")
        now = int(time.time() * 1000)
        with self._lock:
            row = self._db.execute("SELECT * FROM entities WHERE kind=? AND name=?", (kind, name)).fetchone()
            if row is None:
                cur = self._db.execute(
                    "INSERT INTO entities (kind, name, aliases, attrs, origin, created_ms, updated_ms)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (kind, name, json.dumps(list(aliases)), json.dumps(attrs or {}), origin, now, now),
                )
                eid = int(cur.lastrowid or 0)
            else:
                eid = int(row["id"])
                merged = list(dict.fromkeys([*json.loads(row["aliases"]), *aliases]))
                a = {**json.loads(row["attrs"]), **(attrs or {})}
                self._db.execute(
                    "UPDATE entities SET aliases=?, attrs=?, updated_ms=? WHERE id=?",
                    (json.dumps(merged), json.dumps(a), now, eid),
                )
            r = self._db.execute("SELECT * FROM entities WHERE id=?", (eid,)).fetchone()
        return self._entity(r)

    def entities(self) -> list[Entity]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM entities ORDER BY kind, name").fetchall()
        return [self._entity(r) for r in rows]

    def get(self, entity_id: int) -> Entity | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM entities WHERE id=?", (entity_id,)).fetchone()
        return self._entity(r) if r else None

    def find(self, name: str) -> Entity | None:
        n = norm(name)
        return next((e for e in self.entities() if norm(e.name) == n), None)

    def _secure_delete(self, sql: str, args: tuple[object, ...]) -> int:
        """Deleted for good: overwritten (secure_delete), file rebuilt (VACUUM), WAL truncated (ADR-0018)."""
        with self._lock:
            self._db.execute("PRAGMA secure_delete=ON")
            n = int(self._db.execute(sql, args).rowcount)
            if n:
                self._db.execute("VACUUM")
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return n

    def forget(self, entity_id: int) -> bool:
        """Remove an entity and everything learned about it."""
        return self._secure_delete("DELETE FROM entities WHERE id=?", (entity_id,)) > 0

    def forget_phrase(self, phrase: str) -> int:
        return self._secure_delete("DELETE FROM phrases WHERE phrase=?", (norm(phrase),))

    # ------------------------------------------------------------------ phrases
    def phrases(self) -> list[Phrase]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM phrases ORDER BY phrase, picks DESC").fetchall()
        by_phrase: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            by_phrase.setdefault(r["phrase"], []).append(r)
        out = []
        for phrase, rs in by_phrase.items():
            top = rs[0]["picks"]
            runner_up = rs[1]["picks"] if len(rs) > 1 else 0
            for r in rs:
                e = self.get(int(r["entity_id"]))
                if e is None:
                    continue
                learned = r["picks"] == top and r["picks"] >= LEARN_AFTER and top > runner_up
                out.append(Phrase(phrase, e, int(r["picks"]), learned))
        return out

    def learned(self, phrase: str) -> Phrase | None:
        p = norm(phrase)
        return next((x for x in self.phrases() if x.phrase == p and x.learned), None)

    def record_pick(self, phrase: str, entity: Entity) -> Phrase | None:
        """One confirmed pick of `entity` for `phrase`. Returns the phrase when this pick made it learned."""
        p = norm(phrase)
        if not p:
            return None
        before = self.learned(p)
        with self._lock:
            self._db.execute(
                "INSERT INTO phrases (phrase, entity_id, picks, last_ms) VALUES (?,?,1,?)"
                " ON CONFLICT(phrase, entity_id) DO UPDATE SET picks = picks + 1, last_ms = excluded.last_ms",
                (p, entity.id, int(time.time() * 1000)),
            )
        after = self.learned(p)
        if after is not None and (before is None or before.entity.id != after.entity.id):
            return after
        return None

    def learn_from_choice(
        self, command: str, options: Sequence[str], chosen: str, kind: Kind = "other"
    ) -> tuple[str, Phrase | None] | None:
        """The user picked `chosen` among `options` while doing `command`. The ambiguous phrase is the longest
        run of command words that appears in the chosen option and in another one ("Rahul" in "Rahul Mehta"
        and "Rahul Shah"). Returns (phrase, newly learned phrase or None), or None when there is no such
        phrase (a choice between unrelated things teaches nothing about names)."""
        others = [o for o in options if o != chosen]
        if not others:
            return None
        words = _tokens(command)
        chosen_n = f" {norm(chosen)} "
        others_n = [f" {norm(o)} " for o in others]
        best: str | None = None
        for size in range(min(MAX_NGRAM, len(words)), 0, -1):
            for i in range(len(words) - size + 1):
                gram = words[i : i + size]
                if all(w in _STOP for w in gram) or len("".join(gram)) < 3:
                    continue
                g = " " + " ".join(gram) + " "
                if g in chosen_n and any(g in o for o in others_n):
                    best = " ".join(gram)
                    break
            if best:
                break
        if best is None:
            return None
        # A name is learned only when the pick is a fuller name that starts with the shared words ("Rahul" →
        # "Rahul Mehta"); "Save" vs "Save as draft" is a choice of action, not of who.
        if not norm(chosen).startswith(best + " ") or not _name_shaped(chosen, len(best.split())):
            return None
        entity = self.find(chosen) or self.add(chosen, kind, origin="learned")
        return best, self.record_pick(best, entity)

    # ------------------------------------------------------------------ matching
    def _index(self) -> Iterator[tuple[str, Entity, Literal["name", "alias"]]]:
        for e in self.entities():
            yield norm(e.name), e, "name"
            first = norm(e.name).split()
            if len(first) > 1 and len(first[0]) >= 3 and e.kind in ("contact", "client"):
                yield first[0], e, "name"  # "Rahul" for "Rahul Mehta": ambiguous when shared
            for a in e.aliases:
                yield norm(a), e, "alias"

    def match(self, text: str) -> list[Match]:
        """Entity mentions in a command, longest first, never overlapping."""
        words = _tokens(text)
        if not words:
            return []
        index: dict[str, list[tuple[Entity, Literal["name", "alias"]]]] = {}
        for key, e, how in self._index():
            if key:
                index.setdefault(key, []).append((e, how))
        learned = {p.phrase: p for p in self.phrases() if p.learned}
        used = [False] * len(words)
        out: list[Match] = []
        for size in range(min(MAX_NGRAM, len(words)), 0, -1):
            for i in range(len(words) - size + 1):
                if any(used[i : i + size]):
                    continue
                gram = " ".join(words[i : i + size])
                if all(w in _STOP for w in words[i : i + size]) or len(gram.replace(" ", "")) < 3:
                    continue
                m = self._match_gram(gram, index, learned)
                if m is not None:
                    out.append(m)
                    for j in range(i, i + size):
                        used[j] = True
        return out

    def _match_gram(
        self,
        gram: str,
        index: dict[str, list[tuple[Entity, Literal["name", "alias"]]]],
        learned: dict[str, Phrase],
    ) -> Match | None:
        if gram in learned:
            return Match(gram, learned[gram].entity, "learned")
        hits = index.get(gram)
        if not hits and len(gram) >= 4:
            # A misspelling, not extra words: only keys with as many words as the mention.
            same_len = [k for k in index if k.count(" ") == gram.count(" ")]
            close = difflib.get_close_matches(gram, same_len, n=2, cutoff=FUZZY)
            if close:
                near: dict[int, Entity] = {ent.id: ent for ent, _ in index[close[0]]}
                if len(near) == 1:
                    return Match(gram, next(iter(near.values())), "fuzzy")
                return Match(gram, None, "fuzzy", tuple(near.values()))
        if not hits:
            return None
        found: dict[int, tuple[Entity, Literal["name", "alias"]]] = {ent.id: (ent, h) for ent, h in hits}
        if len(found) == 1:
            ent, h = next(iter(found.values()))
            return Match(gram, ent, h)
        return Match(gram, None, "name", tuple(ent for ent, _ in found.values()))

    # ------------------------------------------------------------------ privacy
    def counts(self) -> tuple[int, int]:
        with self._lock:
            e = self._db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            p = self._db.execute("SELECT COUNT(*) FROM phrases").fetchone()[0]
        return int(e), int(p)


def memory_lines(matches: Sequence[Match]) -> list[str]:
    return [m.line() for m in matches]
