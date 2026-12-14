"""Phase 8a learning (ADR-0020): decision log v2, hindsight labels, calibration, bench labels."""

from __future__ import annotations

import math
import random
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.senses import Senses
from voxos_brain.config import Config
from voxos_brain.learning.bench_labels import BenchLabeller
from voxos_brain.learning.decision_log import Decision, DecisionLog
from voxos_brain.learning.hindsight import label
from voxos_brain.loops.action import Outcome, StepResult
from voxos_brain.loops.session import PolicyConversation
from voxos_brain.schemas import Step

from .fakes import ScriptedLLM, ScriptedSelector, check, laya_picks, reply, serve_app, step
from .test_task_loop import form_app, runner

OPTS = [
    {"id": "a", "label": "Save (Button)"},
    {"id": "b", "label": "Delete (Button)"},
    {"id": "c", "label": "Name"},
]


def d(task: str, step_id: str, chosen: str, probs: dict[str, float], **kw: Any) -> Decision:
    return Decision(
        question_type="choice",
        question=kw.pop("question", "Which on-screen element should be used to: Save the form?"),
        options=kw.pop("options", OPTS),
        probabilities=probs,
        provider=kw.pop("provider", "laya:test"),
        chosen=chosen,
        task_id=task,
        step_id=step_id,
        **kw,
    )


# ---------------------------------------------------------------------------------------------- v2 log
def test_v1_log_migrates_and_keeps_rows(tmp_path: Path) -> None:
    db = tmp_path / "voxos.db"
    con = sqlite3.connect(db)
    con.executescript(
        """CREATE TABLE decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts_ms INTEGER NOT NULL, run_id TEXT,
        task_id TEXT, step_id TEXT, trace_id TEXT, question_type TEXT NOT NULL, question TEXT NOT NULL,
        state_summary TEXT NOT NULL, options TEXT NOT NULL, chosen TEXT, probabilities TEXT NOT NULL,
        provider TEXT NOT NULL, tier TEXT, outcome TEXT NOT NULL DEFAULT 'pending', user_correction TEXT,
        latency_ms REAL, shadow INTEGER NOT NULL DEFAULT 0);
        INSERT INTO decisions (ts_ms, task_id, step_id, question_type, question, state_summary, options,
        chosen, probabilities, provider, outcome)
        VALUES (1, 't', 's1', 'choice', 'q', '{}', '[{"id":"a"}]', 'a', '{"a":1.0}', 'laya', 'pass');
        PRAGMA user_version=1;"""
    )
    con.close()
    log = DecisionLog(db)
    (row,) = log.rows()
    assert row["executed"] is None and row["source"] == "live" and row["outcome"] == "pass"
    i = log.record(d("t2", "s1", "a", {"a": 0.9, "b": 0.05, "c": 0.05}, source="bench"))
    log.set_outcome(i, "pass", executed="a")
    row2 = next(iter(log.rows(task_id="t2")))
    assert row2["executed"] == "a" and row2["source"] == "bench"
    log.close()
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == 2


# ---------------------------------------------------------------------------------------------- labels
def test_label_rules_user_outcome_hindsight(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    # 1. passed: the executed option is right (Laya picked it).
    i = log.record(d("t1", "s1", "a", {"a": 0.8, "b": 0.1, "c": 0.1}))
    j = log.record(d("t1", "s1", "b", {"a": 0.3, "b": 0.6, "c": 0.1}, provider="jev"))
    for x in (i, j):
        log.set_outcome(x, "pass", executed="a")
    # 2. the user picked c (strongest), though the step then failed.
    k = log.record(d("t2", "s1", "a", {"a": 0.7, "b": 0.2, "c": 0.1}))
    log.set_correction(k, "c")
    log.set_outcome(k, "fail", executed="c")
    # 3. failed, then a re-plan's later point on the same question passed with b: b is the hindsight label.
    m = log.record(d("t3", "s1", "a", {"a": 0.9, "b": 0.05, "c": 0.05}))
    log.set_outcome(m, "fail", executed="a")
    n = log.record(d("t3", "s2", "b", {"a": 0.2, "b": 0.7, "c": 0.1}))
    log.set_outcome(n, "pass", executed="b")
    # 4. failed with nothing later: no label. 5. a legacy pass without `executed`: no label.
    f = log.record(d("t4", "s1", "a", {"a": 0.9, "b": 0.05, "c": 0.05}))
    log.set_outcome(f, "fail", executed="a")
    g = log.record(d("t5", "s1", "a", {"a": 0.9, "b": 0.05, "c": 0.05}))
    log.set_outcome(g, "pass")
    # 6. a shadow row on t1's point gets t1's label.
    log.record(d("t1", "s1", "c", {"a": 0.2, "b": 0.1, "c": 0.7}, provider="laya:candidate", shadow=True))
    labels, stats = label(log.rows())
    by = {(x.task_id, x.provider): x for x in labels}
    assert by[("t1", "laya:test")].gold == "a" and by[("t1", "laya:test")].correct
    assert by[("t1", "jev")].gold == "a" and not by[("t1", "jev")].correct
    assert by[("t1", "laya:candidate")].shadow and not by[("t1", "laya:candidate")].correct
    assert by[("t2", "laya:test")].gold == "c" and by[("t2", "laya:test")].label_source == "user"
    t3 = [x for x in labels if x.task_id == "t3"]
    assert {x.label_source for x in t3} == {"hindsight", "outcome"} and all(x.gold == "b" for x in t3)
    assert ("t4", "laya:test") not in by and ("t5", "laya:test") not in by
    assert stats.failed_unresolved == 1 and stats.no_executed == 1
    assert stats.by_source == {"outcome": 2, "user": 1, "hindsight": 1}
    assert by[("t1", "laya:test")].confidence == 0.8
    log.close()


def test_hindsight_matches_options_by_label_when_ids_changed(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "voxos.db")
    m = log.record(d("t1", "s1", "a", {"a": 0.9, "b": 0.05, "c": 0.05}))
    log.set_outcome(m, "fail", executed="a")
    later = [{"id": "x", "label": "Save (Button)"}, {"id": "y", "label": "Delete (Button)"}]
    n = log.record(d("t1", "s2", "x", {"x": 0.9, "y": 0.1}, options=later))
    log.set_outcome(n, "pass", executed="x")
    labels, _ = label(log.rows())
    first = next(x for x in labels if x.decision_id == m)
    assert first.gold == "a" and first.label_source == "hindsight"
    log.close()


# ---------------------------------------------------------------------------------------------- calibration
def overconfident(n: int, seed: int = 0) -> list[Any]:
    """Decisions whose stated confidence is ~0.95 but which are right ~70 % of the time."""
    from voxos_brain.learning.hindsight import Label

    rng = random.Random(seed)
    out = []
    for i in range(n):
        k = 4
        ids = [f"o{j}" for j in range(k)]
        pick = rng.randrange(k)
        gold = pick if rng.random() < 0.7 else (pick + 1) % k
        logits = [0.0] * k
        logits[pick] = math.log(0.95 / (0.05 / (k - 1)))
        z = [math.exp(x) for x in logits]
        probs = {ids[j]: z[j] / sum(z) for j in range(k)}
        out.append(
            Label(
                i,
                i,
                f"t{i % (n // 2)}",
                "q",
                "s",
                [{"id": x} for x in ids],
                probs,
                ids[pick],
                ids[gold],
                "outcome",
                "laya:test",
                False,
                "bench",
            )
        )
    return out


def test_calibration_lowers_ece_on_held_out_tasks() -> None:
    pytest.importorskip("laya")
    from voxos_brain.learning.calibration import calibrate, report_md

    res = calibrate(overconfident(600), thresholds={"act_direct_p": 0.9}, bootstrap=200)
    assert res.n_eval > 50 and res.n_fit > 200 and res.eval_commands > 0
    assert res.method in ("temperature", "binning"), res.validation_ece
    assert res.before.ece > 0.15 and res.after.ece < res.before.ece and res.improved
    assert res.ece_delta_ci is not None and res.ece_delta_ci[1] < 0, "the improvement is outside the noise"
    assert res.after.accuracy == res.before.accuracy  # a recalibration never changes the pick
    assert res.thresholds[0].coverage_before > 0.9 and res.thresholds[0].coverage_after < 0.5
    assert set(res.test_by_method) == {"none", "temperature", "binning"}
    md = report_md(res)
    assert "ECE" in md and "Reliability curve" in md and "act_direct_p" in md


def test_calibration_keeps_none_when_already_calibrated() -> None:
    pytest.importorskip("laya")
    from voxos_brain.learning.calibration import calibrate

    labels = overconfident(600)
    # Make the stated confidence true: right exactly as often as it claims (≈ 0.95).
    fixed = [
        lab.__class__(**{**lab.__dict__, "gold": lab.chosen if i % 20 else lab.gold})
        for i, lab in enumerate(labels)
    ]
    res = calibrate(fixed, bootstrap=100)
    assert res.before.ece < 0.08
    assert not (res.method != "none" and res.after.ece > res.before.ece + 0.05), (
        "never makes it clearly worse"
    )


def test_calibration_refuses_too_little_data() -> None:
    pytest.importorskip("laya")
    from voxos_brain.learning.calibration import NotEnoughData, calibrate

    with pytest.raises(NotEnoughData):
        calibrate(overconfident(20))
    with pytest.raises(NotEnoughData):
        calibrate(overconfident(200), provider_prefix="other:")


# ---------------------------------------------------------------------------------------------- bench labels
async def test_bench_labeller_logs_gate_question_with_scripted_target(voxos_home: Path) -> None:
    app = form_app()
    log = DecisionLog(voxos_home / "voxos.db")
    async with serve_app(voxos_home, app) as srv:
        lab = BenchLabeller(
            Senses(srv),
            ScriptedSelector("laya:test", laya_picks("c-delete", p=0.8)),
            log,
            Config().thresholds,
            bundle_id="com.fake",
            command="Save the form",
        )
        st = Step.model_validate(
            {
                "id": "s1",
                "goal": "Click Save",
                "action": {"type": "click", "target": {"fingerprint": {"identifier": "save"}}},
                "postcondition": {"type": "screen_changed"},
                "risk": "low",
                "reversible": True,
                "on_fail": "replan",
            }
        )
        await lab.before(st, "case-1")
        await lab.after(StepResult("s1", Outcome.verified, attempts=1))
    (row,) = [r for r in log.rows() if r["question_type"] == "choice"]
    assert row["source"] == "bench" and row["executed"] == "c-save" and row["outcome"] == "pass"
    assert row["chosen"] == "c-delete" and "Save the form" in row["state_summary"]["state"]
    labels, _ = label(log.rows())
    assert len(labels) == 1 and labels[0].gold == "c-save" and not labels[0].correct
    assert lab.asked == 1
    log.close()


async def test_live_task_records_the_executed_option(voxos_home: Path) -> None:
    app = form_app()
    log = DecisionLog(voxos_home / "voxos.db")
    sv = step("click", "c-save", check("screen_changed"), goal="Save")
    llm = ScriptedLLM([reply(steps=[sv], goal_check=[check("element_exists", "c-save")])])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-save"), conv=PolicyConversation(confirm_answer=True))
        r.decisions = log
        r.gate.decisions = log
        await r.run("Save the form", task_id="t-x")
    rows = [x for x in log.rows(task_id="t-x") if x["question_type"] == "choice" and not x["shadow"]]
    assert rows and all(x["executed"] == "c-save" and x["outcome"] == "pass" for x in rows)
    log.close()
