"""Skill store + replay (ADR-0016): versions on disk, permissions, watch mode, handoffs, T1 tier records."""

from __future__ import annotations

from pathlib import Path

import pytest

from voxos_brain.brain import tiers
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest
from voxos_brain.schemas.generated.ipc.handoff_request import HandoffRequest
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.schemas.generated.skill import SkillStatus
from voxos_brain.skills.compiler import compile_recording
from voxos_brain.skills.recording import Recording
from voxos_brain.skills.replay import ReplayRefused, SkillReplayer, record_run
from voxos_brain.skills.store import SkillStore

from .fakes import El, ScreenApp, serve_app
from .test_skill_compiler import BUNDLE, SAVE, ev, form_recording


class SimUser:
    def __init__(self, confirm: bool = True, handoff: bool = True, stop_at: int | None = None) -> None:
        self.confirm_answer = confirm
        self.handoff_answer = handoff
        self.stop_at = stop_at
        self.confirms: list[ConfirmRequest] = []
        self.handoffs: list[HandoffRequest] = []

    async def confirm(self, req: ConfirmRequest, *, task_id: str) -> bool:
        self.confirms.append(req)
        if self.stop_at is not None and len(self.confirms) == self.stop_at:
            return False
        return self.confirm_answer

    async def choose(self, req: ChoiceRequest, *, task_id: str) -> str | None:
        return None

    async def handoff(self, req: HandoffRequest, *, task_id: str) -> bool:
        self.handoffs.append(req)
        return self.handoff_answer

    async def tell(self, text: str, *, task_id: str) -> None:
        pass


def form_app() -> ScreenApp:
    def save(app: ScreenApp) -> None:
        name = app.find("form_name")
        app.screens["form"].append(
            El("form_saved_summary", role="AXStaticText", title=f"Saved: {name.value if name else ''}")
        )

    return ScreenApp(
        {
            "form": [
                El("form_name", role="AXTextField", value=""),
                El("form_email", role="AXTextField", value=""),
                El("form_category", role="AXPopUpButton", value="Individual"),
                El("form_save", title="Save", on_press=save),
            ]
        },
        "form",
    )


def active_form_skill(store: SkillStore) -> None:
    s = compile_recording(form_recording(), title="Add a client").skill
    store.add(s.model_copy(update={"status": SkillStatus.active}))


def test_store_versions_status_and_match(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "skills")
    s = compile_recording(form_recording(), title="Add a client").skill
    store.add(s)
    with pytest.raises(FileExistsError):
        store.add(s)
    store.add(s.model_copy(update={"version": 2}))
    assert [v.version for v in store.versions("add_a_client")] == [1, 2]
    assert store.get("add_a_client").version == 2  # type: ignore[union-attr]
    assert store.match("add a client named Ravi") == []  # nothing active yet
    store.set_status("add_a_client", 1, SkillStatus.active)
    hits = store.match("please add a client named Ravi")
    assert [(h.skill, h.version) for h, _ in hits] == [("add_a_client", 1)]
    assert store.match("delete the invoice") == []
    assert store.unique_slug("add_a_client") == "add_a_client_2"
    path = tmp_path / "skills" / "add_a_client" / "v1.json"
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        store.get("../etc")


def test_record_run_counts() -> None:
    s = compile_recording(form_recording()).skill
    s = record_run(record_run(s, True), False)
    assert s.stats is not None
    assert (s.stats.runs, s.stats.successes, s.stats.consecutive_failures, s.stats.success_rate) == (
        2,
        1,
        1,
        0.5,
    )


async def test_replay_with_new_params_verifies_every_step_as_t1(voxos_home: Path) -> None:
    store = SkillStore(voxos_home / "skills")
    active_form_skill(store)
    skill = store.active("add_a_client")
    assert skill is not None
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        user = SimUser()
        r = await SkillReplayer(srv, user, preview_ms=0).run(
            skill, {"name": "Ravi", "email": "ravi@x.example", "category": "Company"}
        )
    assert r.status == TaskStatus.done, r.error
    assert app.find("form_name").value == "Ravi"  # type: ignore[union-attr]
    assert app.find("form_category").value == "Company"  # type: ignore[union-attr]
    assert user.confirms == []  # low risk, not watch mode: no questions
    for s in r.steps:
        assert s.tiers and s.tiers[0]["tier"] == "T1" and s.tiers[0]["via"] == "T2"
        assert tiers.audit(s.tiers) == []


async def test_watch_mode_confirms_each_step_and_stops_on_no(voxos_home: Path) -> None:
    s = compile_recording(form_recording()).skill  # a draft: only watch mode may run it
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        user = SimUser(stop_at=3)
        r = await SkillReplayer(srv, user, preview_ms=0).run(s, {}, watch=True, defaults_from_examples=True)
    assert r.status == TaskStatus.cancelled
    assert [c.kind for c in user.confirms] == [ConfirmKind.step] * 3
    assert len(r.steps) == 2
    assert app.find("form_category").value == "Individual"  # type: ignore[union-attr]


async def test_draft_refused_outside_watch_and_bad_params_refused(voxos_home: Path) -> None:
    s = compile_recording(form_recording()).skill
    async with serve_app(voxos_home, form_app()) as srv:
        rep = SkillReplayer(srv, SimUser(), preview_ms=0)
        with pytest.raises(ReplayRefused):
            await rep.run(s, {"name": "a", "email": "b@c.example", "category": "d"})
        active = s.model_copy(update={"status": SkillStatus.active})
        with pytest.raises(ReplayRefused):
            await rep.run(active, {"name": "a"})


async def test_a_bound_value_cannot_raise_the_risk_past_the_skill(voxos_home: Path) -> None:
    s = compile_recording(form_recording()).skill.model_copy(update={"status": SkillStatus.active})
    assert s.permissions.max_risk == Risk.low
    # The category option is a parameter that names the select step's goal: "Set Category to Delete account".
    async with serve_app(voxos_home, form_app()) as srv:
        with pytest.raises(ReplayRefused, match="high risk"):
            await SkillReplayer(srv, SimUser(), preview_ms=0).run(
                s, {"name": "a", "email": "b@c.example", "category": "Delete account"}
            )


async def test_failed_step_stops_the_replay_without_escalating(voxos_home: Path) -> None:
    s = compile_recording(form_recording()).skill.model_copy(update={"status": SkillStatus.active})
    app = form_app()
    app.screens["form"] = [e for e in app.screens["form"] if e.ident != "form_email"]
    async with serve_app(voxos_home, app) as srv:
        r = await SkillReplayer(srv, SimUser(), preview_ms=0).run(
            s.model_copy(update={"steps": [st.model_copy(update={"timeout_ms": 300}) for st in s.steps]}),
            {"name": "a", "email": "b@c.example", "category": "Firm"},
        )
    assert r.status == TaskStatus.failed
    assert len(r.steps) == 2 and "target not found" in (r.error or "")
    assert "no escalation" in (r.steps[-1].error or "")


async def test_secure_step_hands_off_and_never_types(voxos_home: Path) -> None:
    pw = {"role": "AXTextField", "subrole": "AXSecureTextField", "identifier": "pw", "label": "Password"}
    rec = Recording(
        "t", BUNDLE, "Bench",
        [
            ev(1, "secure_focus", fp=pw, secure=True),
            ev(2, "click", fp=SAVE, after={"appeared": [{"identifier": "done"}]}),
        ],
        [],
    )  # fmt: skip
    s = compile_recording(rec).skill.model_copy(update={"status": SkillStatus.active})

    def save(app: ScreenApp) -> None:
        app.screens["f"].append(El("done", role="AXStaticText", title="ok"))

    app = ScreenApp(
        {"f": [El("pw", role="AXTextField", secure=True), El("form_save", title="Save", on_press=save)]}, "f"
    )
    async with serve_app(voxos_home, app) as srv:
        user = SimUser()
        r = await SkillReplayer(srv, user, preview_ms=0).run(s, {})
    assert r.status == TaskStatus.done, r.error
    assert len(user.handoffs) == 1
    assert all(a["action"]["type"] != "set_value" for a in app.acts)
