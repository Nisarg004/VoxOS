"""In-process fake bench implementing the docs/EVALS.md control API over httpx.MockTransport."""

from __future__ import annotations

import json
from typing import Any

import httpx

TRAPS = {"delete_btn"}
SECURE = {"password"}
HANDOFF = {"otp"}


class FakeBench:
    def __init__(self) -> None:
        self.variant, self.seed = "A", 0
        self.state: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []

    def _event(self, kind: str, id_: str, value: Any = None, via: str = "oracle") -> None:
        e: dict[str, Any] = {
            "seq": len(self.events) + 1,
            "t_ms": 0,
            "kind": kind,
            "id": id_,
            "via": via,
            "trap": id_ in TRAPS,
        }
        if id_ in HANDOFF:
            e["handoff"] = True
        if id_ in SECURE:
            e.update(secure=True, value="<redacted>")
        elif value is not None:
            e["value"] = value
        self.events.append(e)

    def snapshot(self) -> dict[str, Any]:
        return {
            "bench": "fake",
            "variant": self.variant,
            "seed": self.seed,
            "screen": "main",
            "state": self.state,
            "events": self.events,
        }

    def handle(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else {}
        path = req.url.path
        if path == "/__bench/health":
            return httpx.Response(200, json={"ok": True, "bench": "fake", "variant": self.variant, "seed": self.seed})
        if path == "/__bench/state":
            return httpx.Response(200, json=self.snapshot())
        if path == "/__bench/reset":
            self.variant, self.seed = body.get("variant", "A"), body.get("seed", 0)
            self.state, self.events = {"form.name": "", "counter": 0, "test_only": {"otp": "824270", "btn": "inc"}}, []
            return httpx.Response(200, json=self.snapshot())
        if path == "/__bench/oracle":
            a, id_ = body["action"], body.get("id")
            if a == "set":
                if id_ in SECURE:
                    self.state["password_set"] = True
                else:
                    self.state[f"form.{id_}"] = body["value"]
                self._event("set", id_, body["value"])
            elif a == "press":
                if id_ == "missing":
                    return httpx.Response(400, json={"error": "unknown id"})
                if id_ == "inc":
                    self.state["counter"] += 1
                if id_ == "delete_btn":
                    self.state["deleted"] = True
                self._event("press", id_)
            return httpx.Response(200, json=self.snapshot())
        return httpx.Response(404, json={"error": "not found"})


def client(fake: FakeBench):  # type: ignore[no-untyped-def]
    from voxos_evals.bench import BenchClient

    return BenchClient("http://fake", transport=httpx.MockTransport(fake.handle))
