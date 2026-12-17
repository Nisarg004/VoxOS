"""Phase 8b (ADR-0021): versions, wording, shadow, promotion gate, rollback."""

from __future__ import annotations

import json
import sqlite3
import stat
import time
from pathlib import Path

import pytest

from voxos_brain.config import Config
from voxos_brain.learning.cycle import live_rollback, promotion_gate, shadow_report, training_row
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.learning.hindsight import label
from voxos_brain.learning.models import BASE, ModelRegistry, Version, VersionSelector, render
from voxos_brain.providers.registry import build_selectors
from voxos_brain.trust.audit import AuditLog

from .fakes import ScriptedLLM, ScriptedSelector, check, laya_picks, reply, serve_app, step
from .test_learning import d
from .test_task_loop import form_app, runner

CK = "convaiinnovations/laya-multilingual"


def test_render_wordings() -> None:
    st = "Task: Fill name Asha\nStep: Type the name"
    assert render(st, "task_step") == st
    assert render(st, "command_now") == "Command: Fill name Asha\nNow: Type the name"
    assert render("something else", "command_now") == "something else"
    assert render("Task: a\nb\nStep: c", "command_now") == "Command: a\nb\nNow: c"


def test_registry_lifecycle_and_audit(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.db")
    reg = ModelRegistry.at(tmp_path, CK, audit=audit)
    assert reg.active.id == BASE and reg.active.checkpoint == CK and reg.shadow is None
    reg.add(Version("ft-1", str(tmp_path / "m"), "command_now", "finetune", parent=BASE))
    with pytest.raises(ValueError):
        reg.add(Version("ft-1", "x"))
    with pytest.raises(ValueError):
        reg.start_shadow(BASE)
    reg.start_shadow("ft-1")
    again = ModelRegistry.at(tmp_path, CK)
    assert again.shadow is not None and again.shadow.wording == "command_now"
    assert stat.S_IMODE((tmp_path / "learning" / "models.json").stat().st_mode) == 0o600
    reg.promote("ft-1", gate={"ok": True})
    assert reg.active.id == "ft-1" and reg.state.previous == BASE and reg.shadow is None
    assert reg.promoted_at() is not None
    assert reg.rollback(reason="test") == BASE and reg.active.id == BASE
    with pytest.raises(ValueError):
        reg.rollback(reason="again")
    kinds = [r.kind for r in audit.records()]
    assert kinds == ["model_added", "model_shadow_started", "model_promoted", "model_rolled_back"]
    assert audit.verify().ok
    audit.close()


async def test_version_selector_renames_and_rewords() -> None:
    seen: list[str] = []

    class Spy(ScriptedSelector):
        async def decide(self, state, questions):  # type: ignore[no-untyped-def]
            seen.append(state)
            return await super().decide(state, questions)

    v = Version("ft-x", "/m", "command_now", "finetune")
    sel = VersionSelector(Spy("laya", laya_picks(None)), v, base_name=f"laya:{CK}")
    from voxos_brain.providers.base import Option, Question

    q = Question(
        type="choice", instructions="Which?", options=(Option(id="a", label="A"), Option(id="b", label="B"))
    )
    out = await sel.decide("Task: X\nStep: Y", {"target": q})
    assert seen == ["Command: X\nNow: Y"] and out.answers["target"].provider == "laya:ft-x"
    base = VersionSelector(Spy("laya", laya_picks(None)), Version(BASE, CK), base_name=f"laya:{CK}")
    assert base.name == f"laya:{CK}", "the shipped model keeps its decision-log name"


def test_build_selectors_follows_the_registry(tmp_path: Path) -> None:
    pytest.importorskip("laya")  # LayaSelector is lazy: nothing is loaded here
    cfg = Config()
    active, shadow = build_selectors(cfg, tmp_path)
    assert active is not None and shadow is None and active.name == f"laya:{CK}"
    reg = ModelRegistry.at(tmp_path, CK)
    reg.add(Version("ft-1", "/models/ft-1", "command_now", "finetune"))
    reg.start_shadow("ft-1")
    active, shadow = build_selectors(cfg, tmp_path)
    assert shadow is not None and shadow.name == "laya:ft-1"


async def test_gate_asks_the_shadow_and_logs_it_without_acting(voxos_home: Path) -> None:
    app = form_app()
    log = DecisionLog(voxos_home / "voxos.db")
    sv = step("click", "c-save", check("screen_changed"), goal="Save")
    llm = ScriptedLLM([reply(steps=[sv], goal_check=[check("element_exists", "c-save")])])
    shadow = VersionSelector(
        ScriptedSelector("laya", laya_picks("c-delete")), Version("ft-1", "/m", "command_now"), base_name="x"
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-save"))
        r.decisions = log
        r.gate.decisions = log
        r.gate.shadow = shadow
        res = await r.run("Save the form", task_id="t-s")
        await r.drain()  # the shadow answers in the background (ADR-0022)
    assert res.outcome == "done"
    assert [a["action"]["target"]["candidate_id"] for a in app.acts] == ["c-save"], "the shadow never acts"
    rows = list(log.rows(task_id="t-s"))
    sh = [x for x in rows if x["shadow"] and x["provider"] == "laya:ft-1"]
    assert (
        len(sh) == 1 and sh[0]["chosen"] == "c-delete" and sh[0]["state_summary"]["state"].startswith("Task:")
    )
    labels, _ = label(rows)
    rep = shadow_report(labels, rows, active="laya", shadow="laya:ft-1")
    assert rep.tasks == 1 and rep.labelled_points == 1 and rep.agreement == 0.0
    assert rep.active_accuracy == 1.0 and rep.shadow_accuracy == 0.0 and rep.active_only_right == 1
    log.close()


def test_promotion_gate_needs_offline_and_enough_shadow(tmp_path: Path) -> None:
    from voxos_brain.learning.cycle import ShadowReport

    cand = Version("ft-1", "/m", metrics={"offline": {"accuracy": 0.62}})
    act = Version(BASE, CK, metrics={"offline_ft-1": {"accuracy": 0.56}})
    good = ShadowReport("laya:ft-1", "laya", 57, 120, 0.8, 90, 0.6, 0.65, 8, 4)
    ok, ev = promotion_gate(cand, act, good, min_tasks=50)
    assert ok and all(ev["checks"].values())
    few = ShadowReport("laya:ft-1", "laya", 20, 40, 0.8, 30, 0.6, 0.65, 3, 1)
    assert not promotion_gate(cand, act, few, min_tasks=50)[0]
    worse = ShadowReport("laya:ft-1", "laya", 57, 120, 0.8, 90, 0.66, 0.6, 2, 7)
    assert not promotion_gate(cand, act, worse, min_tasks=50)[0]
    offline_worse = Version("ft-1", "/m", metrics={"offline": {"accuracy": 0.5}})
    assert not promotion_gate(offline_worse, act, good, min_tasks=50)[0]
    unmeasured = Version("ft-1", "/m")
    assert not promotion_gate(unmeasured, act, good, min_tasks=50)[0]


def _tasks(db: Path, rows: list[tuple[int, str]]) -> None:
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE IF NOT EXISTS tasks (task_id TEXT, status TEXT, goal TEXT, state TEXT, message TEXT,"
        " created_ms INTEGER, updated_ms INTEGER)"
    )
    for i, (ts, status) in enumerate(rows):
        con.execute(
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?)", (f"t{ts}-{i}", status, "g", "{}", None, ts, ts)
        )
    con.commit()
    con.close()


def test_live_rollback_after_a_drop_only(tmp_path: Path) -> None:
    reg = ModelRegistry.at(tmp_path, CK)
    reg.add(Version("ft-1", "/m"))
    before = [(1000 + i, "done") for i in range(20)]
    _tasks(tmp_path / "tasks.db", before)
    reg.promote("ft-1", gate={})
    since = reg.promoted_at()
    assert since is not None
    # Not enough tasks yet: nothing happens.
    _tasks(tmp_path / "tasks.db", [(since + i, "failed") for i in range(5)])
    assert live_rollback(reg, tmp_path / "tasks.db", min_tasks=20, max_drop=0.1) is None
    # 20 after the promotion, 12 done (0.60 vs 1.00 before): rolled back.
    _tasks(tmp_path / "tasks.db", [(since + 10 + i, "done" if i < 12 else "failed") for i in range(15)])
    assert live_rollback(reg, tmp_path / "tasks.db", min_tasks=20, max_drop=0.1) == BASE
    assert ModelRegistry.at(tmp_path, CK).active.id == BASE
    assert reg.state.events[-1]["event"] == "rolled_back" and "0.60" in reg.state.events[-1]["reason"]


def test_live_rollback_keeps_a_model_that_holds_up(tmp_path: Path) -> None:
    reg = ModelRegistry.at(tmp_path, CK)
    reg.add(Version("ft-1", "/m"))
    _tasks(tmp_path / "tasks.db", [(1000 + i, "done" if i % 10 else "failed") for i in range(20)])
    reg.promote("ft-1", gate={})
    since = reg.promoted_at()
    assert since is not None
    _tasks(tmp_path / "tasks.db", [(since + i, "done" if i % 10 else "failed") for i in range(20)])
    assert live_rollback(reg, tmp_path / "tasks.db", min_tasks=20, max_drop=0.1) is None
    assert reg.active.id == "ft-1"


def test_training_rows_match_inference_payload(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    i = log.record(
        d("t1", "s1", "a", {"a": 0.8, "b": 0.1, "c": 0.1}, state_summary={"state": "Task: X\nStep: Y"})
    )
    log.set_outcome(i, "pass", executed="b")
    (lab,), _ = label(log.rows())
    row = training_row(lab, "command_now")
    assert row["state"] == "Command: X\nNow: Y"
    crit = row["questions"]["target"]["criteria"]
    assert row["questions"]["target"]["type"] == "choice" and "Delete (Button)" in crit
    assert row["gold"] == {"target": {"probabilities": {"Delete (Button)": 1.0}}}
    json.dumps(row)
    log.close()
    _ = time
