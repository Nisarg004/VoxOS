"""Decision-model versions: active, shadow, promotion and rollback (PRD §9.3, ADR-0021).

A **version** is what answers the gate's target question: a Laya checkpoint (the Hub id of the shipped one,
or a local fine-tuned directory) and the **wording** of the state it is shown (S17: the wording matters). The
registry (`<support>/learning/models.json`, 0600) says which version is **active** (decides), which is in
**shadow** (answers the same questions in parallel, logged with `shadow = 1`, never acted on) and which was
active before (`previous`, what a rollback restores). Every change is an event in the file and, when an audit
log is given, an audit record.

No file = the shipped checkpoint with the original wording, as before 8b.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from voxos_brain.providers.base import DecisionResult, Health, Location, Question, Selector

Wording = Literal["task_step", "command_now"]
BASE = "base"
_STATE = re.compile(r"\ATask: (?P<command>.*?)\nStep: (?P<goal>.*)\Z", re.S)


def render(state: str, wording: Wording) -> str:
    """The gate's state ("Task: <command>\\nStep: <goal>") in a version's wording. Anything else is passed
    through unchanged."""
    if wording == "task_step":
        return state
    m = _STATE.match(state)
    if m is None:
        return state
    return f"Command: {m['command']}\nNow: {m['goal']}"


@dataclass
class Version:
    id: str
    checkpoint: str  # Hub id or local directory (laya.load reads both)
    wording: Wording = "task_step"
    origin: Literal["shipped", "finetune", "wording"] = "shipped"
    parent: str | None = None
    created_ms: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)  # offline test, shadow, training summaries


@dataclass
class Registry:
    active: str = BASE
    shadow: str | None = None
    previous: str | None = None
    versions: dict[str, Version] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def version(self, vid: str | None) -> Version | None:
        return self.versions.get(vid) if vid else None


class ModelRegistry:
    def __init__(self, path: Path, *, base_checkpoint: str, audit: Any | None = None) -> None:
        self.path = path
        self.audit = audit
        self.base_checkpoint = base_checkpoint
        self.state = self._load()

    @classmethod
    def at(cls, home: Path, base_checkpoint: str, audit: Any | None = None) -> ModelRegistry:
        return cls(home / "learning" / "models.json", base_checkpoint=base_checkpoint, audit=audit)

    def _load(self) -> Registry:
        base = Version(BASE, self.base_checkpoint)
        if not self.path.exists():
            return Registry(versions={BASE: base})
        d = json.loads(self.path.read_text(encoding="utf-8"))
        versions = {k: Version(**v) for k, v in d.get("versions", {}).items()}
        versions[BASE] = Version(**{**asdict(base), **asdict(versions[BASE])}) if BASE in versions else base
        return Registry(
            active=d.get("active", BASE),
            shadow=d.get("shadow"),
            previous=d.get("previous"),
            versions=versions,
            events=d.get("events", []),
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(self.state), f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _event(self, event: str, version: str | None, **data: Any) -> None:
        rec = {"ts_ms": int(time.time() * 1000), "event": event, "version": version, **data}
        self.state.events.append(rec)
        if self.audit is not None:
            self.audit.append(f"model_{event}", {"version": version, **data}, task_id=None, actor="learning")

    # ------------------------------------------------------------------ queries
    @property
    def active(self) -> Version:
        v = self.state.version(self.state.active)
        return v if v is not None else self.state.versions[BASE]

    @property
    def shadow(self) -> Version | None:
        return self.state.version(self.state.shadow)

    def promoted_at(self) -> int | None:
        """When the active version became active (None for the shipped one never promoted)."""
        for e in reversed(self.state.events):
            if (
                e["event"] in ("promoted", "rolled_back")
                and e.get("now_active", e["version"]) == self.state.active
            ):
                return int(e["ts_ms"])
        return None

    # ------------------------------------------------------------------ changes
    def add(self, v: Version) -> Version:
        if v.id in self.state.versions:
            raise ValueError(f"version {v.id} exists")
        v.created_ms = v.created_ms or int(time.time() * 1000)
        self.state.versions[v.id] = v
        self._event("added", v.id, origin=v.origin, wording=v.wording, parent=v.parent)
        self.save()
        return v

    def set_metrics(self, vid: str, key: str, value: Any) -> None:
        self.state.versions[vid].metrics[key] = value
        self.save()

    def start_shadow(self, vid: str) -> None:
        if vid not in self.state.versions:
            raise KeyError(vid)
        if vid == self.state.active:
            raise ValueError("the active version can't also be the shadow")
        self.state.shadow = vid
        self._event("shadow_started", vid)
        self.save()

    def stop_shadow(self) -> None:
        if self.state.shadow is not None:
            self._event("shadow_stopped", self.state.shadow)
            self.state.shadow = None
            self.save()

    def promote(self, vid: str, *, gate: dict[str, Any]) -> None:
        """Make `vid` active (the caller has checked the gate; its evidence is recorded)."""
        if vid not in self.state.versions:
            raise KeyError(vid)
        self.state.previous, self.state.active = self.state.active, vid
        if self.state.shadow == vid:
            self.state.shadow = None
        self._event("promoted", vid, replaced=self.state.previous, gate=gate)
        self.save()

    def rollback(self, *, reason: str) -> str:
        """Back to the version active before the last promotion. Returns the version now active."""
        prev = self.state.previous
        if prev is None or prev not in self.state.versions:
            raise ValueError("nothing to roll back to")
        bad = self.state.active
        self.state.active, self.state.previous = prev, None
        self._event("rolled_back", bad, now_active=prev, reason=reason)
        self.save()
        return prev


# ---------------------------------------------------------------------------------------------- runtime
class VersionSelector:
    """A version as a Selector: renders the state in the version's wording and names itself after it."""

    def __init__(self, inner: Selector, version: Version, *, base_name: str) -> None:
        self.inner = inner
        self.version = version
        self.name = base_name if version.id == BASE else f"laya:{version.id}"
        self.location: Location = inner.location

    async def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult:
        out = await self.inner.decide(render(state, self.version.wording), questions)
        answers = {k: dataclasses.replace(d, provider=self.name) for k, d in out.answers.items()}
        return dataclasses.replace(out, answers=answers)

    async def preload(self) -> None:
        pre: Callable[[], Any] | None = getattr(self.inner, "preload", None)
        if pre is not None:
            await pre()

    @property
    def loaded(self) -> bool:
        return bool(getattr(self.inner, "loaded", False))

    async def health(self) -> Health:
        h = await self.inner.health()
        return Health(self.name, h.location, h.ok, h.detail)

    async def aclose(self) -> None:
        await self.inner.aclose()
