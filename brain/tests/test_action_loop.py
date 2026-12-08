"""ActionLoop / PlanRunner / Verifier against a scripted fake app (no AX, no permissions)."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect

from voxos_brain.brain.verifier import Verifier
from voxos_brain.ipc.codec import encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.action import ActionLoop, Outcome, PlanRunner
from voxos_brain.schemas import Step
from voxos_brain.schemas.generated.common import Condition

Handler = Callable[[dict[str, Any]], dict[str, Any] | None]


class FakeApp:
    """Answers perceive.request / act.execute like the app; records everything it receives."""

    def __init__(self) -> None:
        self.received: list[tuple[float, dict[str, Any]]] = []
        self.values: dict[str, str] = {"name": ""}
        self.exists: set[str] = {"name", "save"}
        self.focused: str | None = None
        self.act_results: list[dict[str, Any]] = []  # queued overrides for act.execute
        self.clipboard = "clip"
        self.ws: ClientConnection | None = None
        self.on_act: Callable[[dict[str, Any]], None] | None = None
        self.authorize_results: list[dict[str, Any]] = []  # queued overrides for act.authorize
        # Vision tier (S12): what OCR reads on the window, and what a click at a box does.
        self.ocr: list[tuple[str, dict[str, float]]] = []
        self.window = {"x": 100.0, "y": 100.0, "w": 800.0, "h": 600.0}
        self.vision_captures = 0
        self.clicked_text: list[str] = []

    def of(self, type_: str) -> list[dict[str, Any]]:
        return [m for _, m in self.received if m["type"] == type_]

    def candidate(self, ident: str) -> dict[str, Any]:
        return {
            "id": f"c-{ident}",
            "role": "AXTextField",
            "identifier": ident,
            "value": self.values.get(ident),
            "enabled": True,
            "focused": self.focused == ident,
            "frame": {"x": 1, "y": 2, "w": 3, "h": 4},
            "source": "ax",
        }

    def perceive(self, p: dict[str, Any]) -> dict[str, Any]:
        located, cands = [], []
        for q in p.get("locate") or []:
            ident = (q.get("fingerprint") or {}).get("identifier")
            if ident in self.exists:
                located.append({"count": 1, "candidate_id": f"c-{ident}"})
                cands.append(self.candidate(ident))
            else:
                located.append({"count": 0})
        return {
            "app": {"bundle_id": p.get("bundle_id") or "com.front", "name": "Fake"},
            "window": {"title": "Fake - Returns"},
            "timestamp": 1,
            "state_hash": f"sha256:{json.dumps(sorted(self.values.items()))}",
            "candidates": cands,
            "secure_fields_present": False,
            "located": located,
        }

    def vision(self, p: dict[str, Any]) -> dict[str, Any]:
        self.vision_captures += 1
        out: dict[str, Any] = {
            "bundle_id": p["bundle_id"],
            "window_frame": self.window,
            "state_hash": f"sha256:v{self.vision_captures}",
            "timestamp": 1,
            "ocr": [{"text": t, "frame": f, "confidence": 1.0} for t, f in self.ocr],
        }
        if p.get("include_image"):
            # 2 image pixels per point: an 800x600 pt window is 1600x1200 px.
            out["image"] = {
                "format": "jpeg",
                "data": "AAAA",
                "width": 1600,
                "height": 1200,
                "points_per_pixel": 0.5,
            }
        return out

    def act(self, p: dict[str, Any]) -> dict[str, Any]:
        if self.on_act:
            self.on_act(p)
        if self.act_results:
            return {"action_id": p["action_id"], **self.act_results.pop(0)}
        a = p["action"]
        point = (a.get("target") or {}).get("point")
        if point is not None:
            for text, f in list(self.ocr):
                if f["x"] <= point["x"] <= f["x"] + f["w"] and f["y"] <= point["y"] <= f["y"] + f["h"]:
                    self.clicked_text.append(text)
                    self.ocr.append((f"Decision: {text}", {"x": 120, "y": 500, "w": 200, "h": 20}))
            return {"action_id": p["action_id"], "ok": True, "method": "vision_click"}
        if a["type"] == "set_value":
            ident = a["target"]["candidate_id"].removeprefix("c-")
            self.values[ident] = a["value"]
        if a["type"] == "read" and a.get("value") == "clipboard":
            return {"action_id": p["action_id"], "ok": True, "value": self.clipboard}
        return {"action_id": p["action_id"], "ok": True, "method": "fake"}

    async def run(self) -> None:
        assert self.ws is not None
        async for raw in self.ws:
            env = json.loads(raw)
            self.received.append((time.monotonic(), env))
            t = env["type"]
            if t == "perceive.request":
                await self.ws.send(
                    encode("perceive.result", self.perceive(env["payload"]), reply_to=env["id"])
                )
            elif t == "act.execute":
                await self.ws.send(encode("act.result", self.act(env["payload"]), reply_to=env["id"]))
            elif t == "vision.capture":
                await self.ws.send(encode("vision.result", self.vision(env["payload"]), reply_to=env["id"]))
            elif t == "act.authorize":
                p = env["payload"]
                res = (
                    self.authorize_results.pop(0)
                    if self.authorize_results
                    else {"ok": True, "method": "authorized"}
                )
                await self.ws.send(
                    encode("act.result", {"action_id": p["action_id"], **res}, reply_to=env["id"])
                )


@pytest.fixture
async def rig(voxos_home: Path) -> AsyncIterator[tuple[BrainServer, FakeApp]]:
    voxos_home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), voxos_home / "ipc.json")
    await srv.start()
    app = FakeApp()
    app.ws = await connect(
        f"ws://127.0.0.1:{srv.port}/", additional_headers={"Authorization": f"Bearer {srv._token}"}
    )
    task = asyncio.create_task(app.run())
    await srv.wait_for_client(2)
    yield srv, app
    task.cancel()
    await app.ws.close()
    await srv.stop()


def fp(ident: str) -> dict[str, Any]:
    return {"fingerprint": {"identifier": ident}}


def step(action: dict[str, Any], post: dict[str, Any], **kw: Any) -> Step:
    base: dict[str, Any] = {
        "id": "s1",
        "goal": "do it",
        "action": action,
        "postcondition": post,
        "risk": "low",
    }
    base |= {"reversible": True, "on_fail": "escalate_tier", "timeout_ms": 600, **kw}
    return Step.model_validate(base)


SET_NAME = {"type": "set_value", "target": fp("name"), "value": "Asha"}
NAME_IS_ASHA = {"type": "element_value_equals", "query": fp("name"), "value": "Asha"}


async def test_preview_comes_first_and_lasts(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    r = await ActionLoop(srv, bundle_id="b", preview_ms=120).run_step(step(SET_NAME, NAME_IS_ASHA))
    assert r.outcome == Outcome.verified and r.first_try_ok
    times = {m["type"]: t for t, m in app.received if m["type"] in ("act.preview", "act.execute")}
    assert times["act.execute"] - times["act.preview"] >= 0.12
    preview, execute = app.of("act.preview")[0]["payload"], app.of("act.execute")[0]["payload"]
    assert preview["action_id"] == execute["action_id"] and preview["preview_ms"] == 120
    assert preview["target_frame"] == {"x": 1, "y": 2, "w": 3, "h": 4}
    # The action carries the state it was decided on and the candidate the app located.
    assert (
        execute["state_hash"].startswith("sha256:")
        and execute["action"]["target"]["candidate_id"] == "c-name"
    )
    assert execute["tier"] == "T2"


async def test_postcondition_failure_retries_then_fails(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    wrong = {"type": "element_value_equals", "query": fp("name"), "value": "Zed"}
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(
        step(SET_NAME, wrong, max_retries=1, timeout_ms=200)
    )
    assert r.outcome == Outcome.failed and r.attempts == 2
    assert "postcondition failed" in (r.error or "") and "no higher tier" in (r.error or "")
    assert len(app.of("act.execute")) == 2


async def test_stale_state_is_retried(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.act_results = [{"ok": False, "error": {"code": "stale_state", "message": "changed"}}]
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(step(SET_NAME, NAME_IS_ASHA))
    assert r.outcome == Outcome.verified and not r.first_try_ok and r.attempts == 2
    assert r.attempt_errors == ["stale_state: changed"]


async def test_failed_action_that_took_effect_is_not_repeated(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig

    def side_effect(p: dict[str, Any]) -> None:
        app.values["name"] = "Asha"  # it happened, but the app reports a failure (e.g. window torn down)

    app.on_act = side_effect
    app.act_results = [{"ok": False, "error": {"code": "failed", "message": "AXPress failed"}}]
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(step(SET_NAME, NAME_IS_ASHA))
    assert r.outcome == Outcome.verified
    assert len(app.of("act.execute")) == 1, "verified before retrying: no second action"


async def test_secure_field_becomes_a_handoff(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.act_results = [{"ok": False, "error": {"code": "handoff_required_secure_field", "message": "secure"}}]
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(step(SET_NAME, NAME_IS_ASHA))
    assert r.outcome == Outcome.handoff and r.attempts == 1
    await asyncio.sleep(0.05)  # broadcasts are fire-and-forget
    assert app.of("handoff.request")[0]["payload"]["reason"] == "secure_field"


async def test_target_not_found_waits_then_fails(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    act = {"type": "click", "target": fp("missing")}
    post = {"type": "element_exists", "query": fp("missing")}
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(
        step(act, post, max_retries=0, timeout_ms=300)
    )
    assert (
        r.outcome == Outcome.failed and r.error == "target not found (no higher tier: the vision tier is off)"
    )
    assert app.of("act.execute") == [], "never act without a located target"


async def test_untargeted_keys_get_the_task_app(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    keys = {"type": "key_combo", "keys": ["cmd", "s"]}
    post = {"type": "window_title_contains", "value": "returns"}
    r = await ActionLoop(srv, bundle_id="com.bench", preview_ms=1).run_step(step(keys, post))
    assert r.outcome == Outcome.verified
    assert app.of("act.execute")[0]["payload"]["action"]["bundle_id"] == "com.bench"


async def test_wait_for_polls_without_acting(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.exists.discard("later")
    asyncio.get_running_loop().call_later(0.3, app.exists.add, "later")
    cond = {"type": "element_exists", "query": fp("later")}
    r = await ActionLoop(srv, bundle_id="b").run_step(
        step({"type": "wait_for", "condition": cond, "timeout_ms": 2000}, cond)
    )
    assert r.outcome == Outcome.verified
    assert app.of("act.execute") == [] and app.of("act.preview") == []


async def test_plan_runner_updates_and_interrupt(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    runner = PlanRunner(srv, bundle_id="b", preview_ms=1)

    pending: list[asyncio.Task[None]] = []

    def interrupt(p: dict[str, Any]) -> None:
        assert app.ws is not None
        pending.append(asyncio.ensure_future(app.ws.send(encode("user.interrupt", {"reason": "esc"}))))

    app.on_act = interrupt
    app.act_results = [{"ok": False, "error": {"code": "cancelled", "message": "stopped: esc"}}]
    plan = [step(SET_NAME, NAME_IS_ASHA), step(SET_NAME, NAME_IS_ASHA, id="s2")]
    result = await runner.run(plan, title="t")
    assert result.status.value == "paused" and len(result.steps) == 1
    assert result.steps[0].outcome == Outcome.cancelled
    await asyncio.sleep(0.05)
    assert runner.interrupt_reason == "esc"
    updates = [m["payload"]["status"] for m in app.of("task.update")]
    assert updates == ["running", "paused"]


async def test_plan_runner_done(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    result = await PlanRunner(srv, bundle_id="b", preview_ms=1).run([step(SET_NAME, NAME_IS_ASHA)])
    assert result.status.value == "done" and not result.handoff
    await asyncio.sleep(0.05)
    last = app.of("task.update")[-1]["payload"]
    assert last["status"] == "done" and last["steps"][0]["status"] == "verified"


@pytest.mark.parametrize(
    ("cond", "ok"),
    [
        ({"type": "element_exists", "query": fp("save")}, True),
        ({"type": "element_absent", "query": fp("nope")}, True),
        ({"type": "element_absent", "query": fp("save")}, False),
        ({"type": "element_value_matches", "query": fp("name"), "pattern": "^$"}, True),
        ({"type": "window_title_contains", "value": "RETURNS"}, True),
        ({"type": "app_frontmost", "bundle_id": "com.front"}, True),
        ({"type": "clipboard_equals", "value": "clip"}, True),
        ({"type": "ocr_text_contains", "value": "x"}, False),
        ({"type": "vlm_judgement", "question": "?"}, False),
        ({"type": "element_exists", "query": {"candidate_id": "c1"}}, False),
    ],
)
async def test_verifier_types(rig: tuple[BrainServer, FakeApp], cond: dict[str, Any], ok: bool) -> None:
    srv, _ = rig
    check = await Verifier(srv, "b").check(Condition.model_validate(cond))
    assert check.ok is ok, check


async def test_verifier_files(rig: tuple[BrainServer, FakeApp], tmp_path: Path) -> None:
    srv, _ = rig
    f = tmp_path / "out.txt"
    v = Verifier(srv)
    assert not (await v.check(Condition.model_validate({"type": "file_exists", "path": str(f)}))).ok
    f.write_text("ACK-123")
    assert (await v.check(Condition.model_validate({"type": "file_exists", "path": str(f)}))).ok
    assert (
        await v.check(Condition.model_validate({"type": "file_contains", "path": str(f), "value": "ACK"}))
    ).ok


async def test_screen_changed_uses_the_pre_action_hash(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    changed = step(SET_NAME, {"type": "screen_changed"})
    r = await ActionLoop(srv, bundle_id="b", preview_ms=1).run_step(changed)
    assert r.outcome == Outcome.verified and r.baseline_hash is not None
    # Same value again: the state hash does not change, so screen_changed fails (and is not retried).
    loop = ActionLoop(srv, bundle_id="b", preview_ms=1, retry_unverified=False)
    again = await loop.run_step(step(SET_NAME, {"type": "screen_changed"}, timeout_ms=300))
    assert again.outcome == Outcome.failed and again.attempts == 1
    assert "unchanged" in (again.error or "")
    assert len(app.of("act.execute")) == 2


async def test_screen_changed_without_baseline_fails(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, _ = rig
    check = await Verifier(srv, "b").check(Condition.model_validate({"type": "screen_changed"}))
    assert not check.ok


# ---------------------------------------------------------------- browser tier (T3, ADR-0014)


class FakeBrowser:
    """Stands in for BrowserSession: DOM perception of one field, records performed actions."""

    bundle_id = "com.google.Chrome"
    connected = True

    class endpoint:
        pid = 7

    def __init__(self) -> None:
        self.value = ""
        self.performed: list[Any] = []

    async def perceive(self, **kw: Any) -> Any:
        from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult

        cand = {
            "id": "d-name",
            "role": "AXTextField",
            "identifier": "name",
            "value": self.value,
            "enabled": True,
            "focused": False,
            "frame": {"x": 1, "y": 2, "w": 3, "h": 4},
            "source": "dom",
        }
        return PerceiveResult.model_validate(
            {
                "app": {"bundle_id": self.bundle_id, "name": "Google Chrome"},
                "timestamp": 1,
                "url": "http://127.0.0.1:47812/",
                "state_hash": f"sha256:dom-{self.value}",
                "candidates": [cand],
                "secure_fields_present": False,
                "located": [{"count": 1, "candidate_id": "d-name"}] if kw.get("locate_queries") else None,
            }
        )

    async def perform(self, request: Any, *, timeout_s: float, cancel: Any = None) -> Any:
        from voxos_brain.schemas.generated.ipc.act_result import ActResult

        self.performed.append(request)
        self.value = request.action.value or ""
        return ActResult(action_id=request.action_id, ok=True, method="dom_fill")


async def test_browser_actions_need_the_apps_authorization(rig: tuple[BrainServer, FakeApp]) -> None:
    from voxos_brain.brain.senses import Senses

    srv, app = rig
    browser = FakeBrowser()
    loop = ActionLoop(srv, bundle_id="com.google.Chrome", preview_ms=1, senses=Senses(srv, browser))  # type: ignore[arg-type]
    post = {"type": "element_value_equals", "query": fp("name"), "value": "Asha"}
    r = await loop.run_step(step(SET_NAME, post))
    assert r.outcome == Outcome.verified and r.method == "dom_fill"
    order = [m["type"] for _, m in app.received if m["type"].startswith("act.")]
    assert order == ["act.preview", "act.authorize"], "preview, then the guard, then the DOM action"
    auth = app.of("act.authorize")[0]["payload"]
    assert auth["tier"] == "T3" and auth["action_id"] == app.of("act.preview")[0]["payload"]["action_id"]
    assert app.of("act.execute") == [] and app.of("perceive.request") == [], (
        "the DOM tier never asks the app's AX"
    )
    assert len(browser.performed) == 1


async def test_refused_authorization_means_nothing_happens(rig: tuple[BrainServer, FakeApp]) -> None:
    from voxos_brain.brain.senses import Senses

    srv, app = rig
    browser = FakeBrowser()
    app.authorize_results = [{"ok": False, "error": {"code": "paused", "message": "Esc"}}]
    loop = ActionLoop(srv, bundle_id="com.google.Chrome", preview_ms=1, senses=Senses(srv, browser))  # type: ignore[arg-type]
    post = {"type": "element_value_equals", "query": fp("name"), "value": "Asha"}
    r = await loop.run_step(step(SET_NAME, post))
    assert r.outcome == Outcome.cancelled
    assert browser.performed == [], "a refused T3 action is never performed"
