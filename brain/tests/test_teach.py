"""Teach mode, brain side (ADR-0016): recorder IPC, review edits, validation run, narration routing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.normalizer import normalize
from voxos_brain.brain.router import Intent, Router
from voxos_brain.ipc.codec import encode
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.ipc.skill_review_result import (
    ReviewEdit,
    SkillReviewOutcome,
    SkillReviewResult,
)
from voxos_brain.schemas.generated.skill import SkillStatus
from voxos_brain.skills.compiler import compile_recording
from voxos_brain.skills.service import TEACH_CANCEL, TEACH_STOP, TeachService
from voxos_brain.skills.store import SkillStore
from voxos_brain.skills.teach import AcceptingReviewer, Teacher, TeachSession, apply_review, review_request

from .fakes import ScreenApp, serve_app
from .test_skill_compiler import form_recording
from .test_skill_replay import SimUser, form_app


class TeachApp(ScreenApp):
    """The fake app plus a recorder: on start it 'records' the form demo; stop reports the count."""

    def __init__(self, base: ScreenApp, events: list[dict[str, Any]]) -> None:
        super().__init__(base.screens, base.screen)
        self.demo = events
        self.sid = ""

    async def run(self) -> None:
        assert self.ws is not None
        async for raw in self.ws:
            env = json.loads(raw)
            t, p = env["type"], env["payload"]
            if t == "teach.record":
                self.sid = p["session_id"]
                if p["action"] == "start":
                    st = {
                        "session_id": self.sid,
                        "recording": True,
                        "bundle_id": "com.voxos.bench",
                        "app_name": "Bench",
                    }
                    await self.ws.send(encode("teach.status", st, reply_to=env["id"]))
                    for e in self.demo:
                        await self.ws.send(encode("teach.event", {**e, "session_id": self.sid}))
                else:
                    st = {"session_id": self.sid, "recording": False, "events": len(self.demo)}
                    await self.ws.send(encode("teach.status", st, reply_to=env["id"]))
            elif t == "perceive.request":
                await self.ws.send(encode("perceive.result", self.perceive(p), reply_to=env["id"]))
            elif t == "act.execute":
                await self.ws.send(encode("act.result", self.act(p), reply_to=env["id"]))


def demo_events() -> list[dict[str, Any]]:
    return [e.model_dump(mode="json", exclude_none=True) for e in form_recording().events]


async def test_session_records_events_and_teacher_activates_after_validation(voxos_home: Path) -> None:
    app = TeachApp(form_app(), demo_events())
    store = SkillStore(voxos_home / "skills")
    async with serve_app(voxos_home, app) as srv:
        srv.on("teach.event", lambda m, c: _collect(session, m))
        session = TeachSession(srv)
        st = await session.start()
        assert st.bundle_id == "com.voxos.bench"
        session.add_narration("naam likho", 1500, 1800)
        rec = await session.stop()
        assert len(rec.events) == 5 and rec.app_name == "Bench"
        user, reviewer = SimUser(), AcceptingReviewer()
        out = await Teacher(srv, store, user, reviewer, preview_ms=0).finish(rec, title="Add a client")
    assert out.status == "active", out.message
    assert reviewer.seen and reviewer.seen[0].steps[0].label == "naam likho"
    assert user.confirms[0].request_id.startswith("ready-")
    assert len(user.confirms) == 1 + 4  # ready? + one per step
    saved = store.active("add_a_client")
    assert saved is not None and saved.stats is not None and saved.stats.runs == 1
    assert app.find("form_name").value == "Kiran Rao"  # type: ignore[union-attr]  # the demo value


async def _collect(session: TeachSession, msg: Any) -> None:
    session.on_event(msg.payload)


async def test_not_ready_keeps_the_skill_validating(voxos_home: Path) -> None:
    store = SkillStore(voxos_home / "skills")
    async with serve_app(voxos_home, form_app()) as srv:
        out = await Teacher(srv, store, SimUser(confirm=False), AcceptingReviewer(), preview_ms=0).finish(
            form_recording()
        )
    assert out.status == "validating"
    assert store.get(out.skill.skill).status == SkillStatus.validating  # type: ignore[union-attr]


def test_apply_review_edits() -> None:
    res = compile_recording(form_recording(), title="Add a client")
    req = review_request(res, "Bench")
    assert [s.params for s in req.steps][:3] == [["name"], ["email"], ["category"]]
    r = SkillReviewResult(
        request_id=req.request_id,
        outcome=SkillReviewOutcome.save,
        title="New client",
        edits=[ReviewEdit(step_id="s2", delete=True), ReviewEdit(step_id="s4", label="Save it", risky=True)],
        fixed_params=["category"],
    )
    s = apply_review(res.skill, r)
    assert s is not None
    assert [st.id for st in s.steps] == ["s1", "s3", "s4"]
    assert s.steps[1].action.value == "Firm"  # fixed at the demo value
    assert [p.name for p in s.params] == ["name"]  # email went with its step, category is fixed
    assert s.steps[2].goal == "Save it" and s.steps[2].risk == Risk.high
    assert s.permissions.max_risk == Risk.high
    assert s.skill == "new_client" and s.title == "New client"
    discard = SkillReviewResult(request_id="x", outcome=SkillReviewOutcome.discard)
    assert apply_review(res.skill, discard) is None


@pytest.mark.parametrize(
    "text", ["done", "Done.", "ho gaya", "stop teaching", "that's it", "bas", "finish recording"]
)
def test_stop_phrases(text: str) -> None:
    assert TEACH_STOP.match(text)


@pytest.mark.parametrize("text", ["now type the name", "click save", "doneness check", "basic details"])
def test_narration_is_not_a_stop(text: str) -> None:
    assert not TEACH_STOP.match(text) and not TEACH_CANCEL.match(text)


@pytest.mark.parametrize(
    "text",
    ["I'll show you how to add a client", "let me show you how to file this", "watch me do this", "seekho"],
)
def test_teach_wording_routes_to_teach(text: str) -> None:
    assert Router.rules(normalize(text)) == Intent.teach


async def test_service_routes_narration_and_finishes_on_done(voxos_home: Path) -> None:
    app = TeachApp(form_app(), demo_events())
    said: list[str] = []

    async def say(t: str) -> None:
        said.append(t)

    async with serve_app(voxos_home, app) as srv:
        svc = TeachService(
            srv, SimUser(confirm=False), home=voxos_home, say=say, reviewer=AcceptingReviewer(), preview_ms=0
        )
        assert await svc.start()
        assert not await svc.start()  # already recording
        await svc.utterance("type the client's name")
        assert svc.session is not None and len(svc.session.narration) == 1
        await svc.utterance("ho gaya")
        assert not svc.active
        assert svc.finishing is not None
        out = await svc.finishing
    assert out.status == "validating", out.message
    assert "Saved" in said[-1]
