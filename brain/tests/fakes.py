"""Fakes for the task loop tests: a screen-model app over real IPC, a scripted planner, scripted selectors."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from websockets.asyncio.client import ClientConnection, connect

from voxos_brain.ipc.codec import encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.providers.base import (
    Decision,
    DecisionResult,
    Health,
    Image,
    LLMResult,
    Location,
    M,
    Question,
    Usage,
)
from voxos_brain.providers.errors import ProviderError


@dataclass
class El:
    ident: str
    role: str = "AXButton"
    title: str | None = None
    value: str | None = None
    secure: bool = False
    on_press: Callable[[ScreenApp], None] | None = None
    near: list[str] | None = None
    label: str | None = None
    ax_id: str | None = None  # the identifier AX exposes (an app update may rename it); default = ident

    @property
    def exposed(self) -> str:
        return self.ax_id or self.ident


@dataclass
class ScreenApp:
    """A tiny app: named screens of elements. Answers perceive/act like VoxOS.app; records every act."""

    screens: dict[str, list[El]]
    screen: str
    acts: list[dict[str, Any]] = field(default_factory=list)
    ws: ClientConnection | None = None
    fail_acts: int = 0  # the next N acts report failed
    # The run recorder (ADR-0019): every record.control, and a refusal to answer start with (e.g. permission).
    records: list[dict[str, Any]] = field(default_factory=list)
    record_refusal: str | None = None
    # The fast path (ADR-0024): every fast.run received, and how to answer it (None = "pass").
    fast_runs: list[dict[str, Any]] = field(default_factory=list)
    fast: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
    # Acting modes (ADR-0030): the mode this app reports on connect (None = sends no mode.state), every
    # act.preview it was shown, and an error code it answers every act.execute with (like the real guard).
    mode: str | None = None
    previews: list[dict[str, Any]] = field(default_factory=list)
    refuse_code: str | None = None

    def elements(self) -> list[El]:
        return self.screens[self.screen]

    def find(self, ident: str) -> El | None:
        return next((e for e in self.elements() if e.ident == ident), None)

    def by_exposed(self, exposed: str) -> El | None:
        return next((e for e in self.elements() if e.exposed == exposed), None)

    def cand(self, e: El) -> dict[str, Any]:
        c: dict[str, Any] = {
            "id": f"c-{e.exposed}",
            "role": e.role,
            "identifier": e.exposed,
            "enabled": True,
            "focused": False,
            "frame": {"x": 1, "y": 2, "w": 3, "h": 4},
            "source": "ax",
            "path_fingerprint": f"/{self.screen}/{e.exposed}",
        }
        if e.near:
            c["nearby_text"] = e.near
        if e.label:
            c["label"] = e.label
        if e.title:
            c["title"] = e.title
        if e.secure:
            c["subrole"] = "AXSecureTextField"
            c["value_redacted"] = True
        elif e.value is not None:
            c["value"] = e.value
        return c

    def state_hash(self) -> str:
        raw = json.dumps([self.screen, [(e.ident, e.value) for e in self.elements()]])
        return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()

    def _matches(self, q: dict[str, Any], e: El) -> bool:
        fp = q.get("fingerprint") or {}
        if fp.get("identifier") and fp["identifier"] != e.exposed:
            return False
        if fp.get("role") and fp["role"] != e.role:
            return False
        if not fp.get("identifier") and fp.get("title") and fp["title"] != e.title:
            return False
        if q.get("title_contains"):
            texts = [t for t in (e.title, e.value) if t]
            if not any(q["title_contains"].lower() in t.lower() for t in texts):
                return False
        if q.get("role") and q["role"] != e.role:
            return False
        return bool(fp.get("identifier") or fp.get("title") or q.get("title_contains"))

    def perceive(self, p: dict[str, Any]) -> dict[str, Any]:
        located = []
        pinned: list[El] = []
        for q in p.get("locate") or []:
            hits = [e for e in self.elements() if self._matches(q, e)]
            located.append(
                {"count": len(hits), "candidate_id": f"c-{hits[0].exposed}"} if hits else {"count": 0}
            )
            pinned += hits[:1]
        # Like the app's pruner: re-located elements are pinned first.
        ordered = pinned + [e for e in self.elements() if e not in pinned]
        cands = [self.cand(e) for e in ordered]
        n = p.get("max_candidates") or 15
        return {
            "app": {"bundle_id": p.get("bundle_id") or "com.fake", "name": "Fake"},
            "window": {"title": f"Fake - {self.screen}"},
            "timestamp": 1,
            "state_hash": self.state_hash(),
            "candidates": cands[:n],
            "secure_fields_present": any(e.secure for e in self.elements()),
            "located": located,
        }

    def act(self, p: dict[str, Any]) -> dict[str, Any]:
        self.acts.append(p)
        if self.refuse_code:
            return {
                "action_id": p["action_id"],
                "ok": False,
                "error": {"code": self.refuse_code, "message": f"refused by the app ({self.refuse_code})"},
            }
        if self.fail_acts:
            self.fail_acts -= 1
            return {"action_id": p["action_id"], "ok": False, "error": {"code": "failed", "message": "fake"}}
        a = p["action"]
        target = (a.get("target") or {}).get("candidate_id", "").removeprefix("c-")
        e = self.by_exposed(target) if target else None
        if e is not None and e.secure and a["type"] in ("set_value", "type_text"):
            return {
                "action_id": p["action_id"],
                "ok": False,
                "error": {"code": "handoff_required_secure_field", "message": "secure"},
            }
        if a["type"] in ("set_value", "select_option") and e is not None:
            e.value = a.get("value")
        elif a["type"] == "click" and e is not None and e.on_press:
            e.on_press(self)
        if a["type"] == "read" and e is not None:
            return {"action_id": p["action_id"], "ok": True, "value": e.value, "method": "fake"}
        return {"action_id": p["action_id"], "ok": True, "method": "fake"}

    async def run(self) -> None:
        assert self.ws is not None
        if self.mode is not None:
            await self.ws.send(encode("mode.state", {"mode": self.mode, "drive_allowed": False}))
        async for raw in self.ws:
            env = json.loads(raw)
            t = env["type"]
            if t == "act.preview":
                self.previews.append(env["payload"])
            elif t == "perceive.request":
                await self.ws.send(
                    encode("perceive.result", self.perceive(env["payload"]), reply_to=env["id"])
                )
            elif t == "act.execute":
                await self.ws.send(encode("act.result", self.act(env["payload"]), reply_to=env["id"]))
            elif t == "record.control":
                await self.ws.send(encode("record.status", self.record(env["payload"]), reply_to=env["id"]))
            elif t == "fast.run":
                self.fast_runs.append(env["payload"])
                reply = self.fast(env["payload"]) if self.fast else None
                payload = reply or {
                    "command_id": env["payload"]["command_id"],
                    "status": "pass",
                    "reason": "fake",
                }
                await self.ws.send(encode("fast.result", payload, reply_to=env["id"]))

    def record(self, p: dict[str, Any]) -> dict[str, Any]:
        """Like the app's RecorderResponder: start remembers the path; stop writes a movie + sidecar."""
        self.records.append(p)
        run, action = p["run_id"], p["action"]
        started = next((r for r in self.records if r["run_id"] == run and r["action"] == "start"), None)
        if action == "start" and self.record_refusal:
            return {"run_id": run, "state": "failed", "error": self.record_refusal}
        if started is None:
            return {"run_id": run, "state": "failed", "error": "not recording"}
        path = Path(started["path"])
        if action == "stop":
            path.write_bytes(b"fake movie " + run.encode())
            status = {
                "run_id": run,
                "state": "stopped",
                "path": str(path),
                "started_ms": 1_000,
                "ended_ms": 9_000,
                "frames": 42,
                "width": 1280,
                "height": 800,
                "bytes": path.stat().st_size,
                "display_frame": {"x": 0, "y": 0, "w": 1280, "h": 800},
                "gaps": [{"from_ms": 2_000, "to_ms": 3_000, "reason": "handoff"}]
                if any(r["run_id"] == run and r["action"] == "pause" for r in self.records)
                else [],
            }
            path.with_suffix(".json").write_text(json.dumps(status))
            return status
        state = "paused" if action == "pause" else "recording"
        return {"run_id": run, "state": state, "path": str(path), "started_ms": 1_000}


@asynccontextmanager
async def serve_app(home: Path, app: ScreenApp) -> AsyncIterator[BrainServer]:
    home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 (test setup)
    srv = BrainServer(secrets.token_hex(32), home / "ipc.json")
    await srv.start()
    app.ws = await connect(
        f"ws://127.0.0.1:{srv.port}/", additional_headers={"Authorization": f"Bearer {srv._token}"}
    )
    task = asyncio.create_task(app.run())
    await srv.wait_for_client(2)
    try:
        yield srv
    finally:
        task.cancel()
        await app.ws.close()
        await srv.stop()


class ScriptedLLM:
    """A StructuredLLM that returns queued replies (dicts validated into the output model) or raises."""

    location: Location = "cloud"
    name = "fake-llm"

    def __init__(
        self, replies: Sequence[dict[str, Any] | ProviderError | Callable[[str], dict[str, Any]]]
    ) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def complete_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]:
        self.prompts.append(user)
        if not self.replies:
            raise AssertionError("ScriptedLLM: no reply queued")
        r = self.replies.pop(0)
        if isinstance(r, ProviderError):
            raise r
        if callable(r):
            r = r(user)
        return LLMResult(output.model_validate(r), Usage(100, 50, 0.01, 5.0), "fake", 1)

    async def health(self) -> Health:
        return Health(self.name, "cloud", True)

    async def aclose(self) -> None:
        return None


class StreamingScriptedLLM(ScriptedLLM):
    """ScriptedLLM that also streams (ADR-0032): each reply's JSON in `chunk` characters, `delay_s` apart,
    after `first_s`. A queued ProviderError fails the stream after `fail_after` characters (or at once)."""

    def __init__(
        self,
        replies: Sequence[dict[str, Any] | ProviderError | Callable[[str], dict[str, Any]]],
        *,
        chunk: int = 24,
        delay_s: float = 0.005,
        first_s: float = 0.0,
        fail_after: int | None = None,
        fail_text: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(replies)
        self.chunk, self.delay_s, self.first_s = chunk, delay_s, first_s
        self.fail_after, self.fail_text = fail_after, fail_text
        self.streams = 0
        self.stream_ended: list[float] = []

    async def stream_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        on_text: Callable[[str], None],
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]:
        self.streams += 1
        self.prompts.append(user)
        if not self.replies:
            raise AssertionError("StreamingScriptedLLM: no reply queued")
        r = self.replies.pop(0)
        await asyncio.sleep(self.first_s)
        if isinstance(r, ProviderError):
            text = json.dumps(self.fail_text or {})
            for i in range(0, min(len(text), self.fail_after or 0), self.chunk):
                on_text(text[i : min(i + self.chunk, self.fail_after or 0)])
                await asyncio.sleep(self.delay_s)
            raise r
        if callable(r):
            r = r(user)
        text = json.dumps(r)
        for i in range(0, len(text), self.chunk):
            on_text(text[i : i + self.chunk])
            await asyncio.sleep(self.delay_s)
        self.stream_ended.append(time.monotonic())
        return LLMResult(output.model_validate(r), Usage(100, 50, 0.01, 5.0), "fake", 1)


class ScriptedSelector:
    """Selector whose choice per question comes from a function (question id, Question) → Decision."""

    location: Location = "local"

    def __init__(self, name: str, fn: Callable[[str, Question], Decision]) -> None:
        self.name = name
        self.fn = fn
        self.calls: list[dict[str, Question]] = []

    async def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult:
        self.calls.append(questions)
        return DecisionResult({qid: self.fn(qid, q) for qid, q in questions.items()}, Usage(cost_usd=0.001))

    async def health(self) -> Health:
        return Health(self.name, self.location, True)

    async def aclose(self) -> None:
        return None


def laya_picks(
    pick: Callable[[Question], str] | str | None, p: float = 0.95, risk: int = 0
) -> Callable[[str, Question], Decision]:
    """Laya-like decisions: `pick` = option id (or a function of the question; None = the planner's/first)."""

    def fn(qid: str, q: Question) -> Decision:
        if q.type == "score":
            probs = {str(i): (0.9 if i == risk else 0.1 / (len(q.levels) - 1)) for i in range(len(q.levels))}
            return Decision("score", "laya", score=risk, probabilities=probs, answer_confidence=0.9)
        ids = [o.id for o in q.options]
        chosen = pick(q) if callable(pick) else (pick if pick in ids else ids[0])
        rest = (1 - p) / max(1, len(ids) - 1)
        probs = {i: (p if i == chosen else rest) for i in ids}
        return Decision("choice", "laya", choice=chosen, probabilities=probs, answer_confidence=p)

    return fn


def llm_picks(pick: str | None) -> Callable[[str, Question], Decision]:
    def fn(qid: str, q: Question) -> Decision:
        ids = [o.id for o in q.options]
        return Decision("choice", "jev", choice=pick if pick in ids else ids[-1])

    return fn


def step(
    action: str,
    target: str | None,
    expect: dict[str, Any],
    *,
    value: str | None = None,
    risk: str = "low",
    goal: str = "do it",
    keys: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "goal": goal,
        "action": action,
        "target": target,
        "value": value,
        "keys": keys,
        "bundle_id": None,
        "url": None,
        "direction": None,
        "amount": None,
        "wait": None,
        "expect": expect,
        "risk": risk,
        "reversible": risk == "low",
    }


def check(
    type_: str, target: str | None = None, *, value: str | None = None, text: str | None = None
) -> dict[str, Any]:
    return {
        "type": type_,
        "target": target,
        "role": None,
        "text": text,
        "value": value,
        "pattern": None,
        "bundle_id": None,
    }


def reply(
    status: str = "act",
    steps: list[dict[str, Any]] | None = None,
    *,
    finished: bool = True,
    goal_check: list[dict[str, Any]] | None = None,
    message: str | None = None,
    options: list[str] | None = None,
    intent: str = "single_action",
    requests: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "requests": requests if requests is not None else ["the command"],
        "status": status,
        "message": message,
        "options": options,
        "steps": steps or [],
        "finished_after_steps": finished,
        "goal_check": goal_check or [],
    }


class _Unused(BaseModel):
    pass
