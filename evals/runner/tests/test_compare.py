"""`voxos-eval compare` (ADR-0021): the promotion gate's suite check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxos_evals.compare import compare


def run(tmp: Path, name: str, success: float, wrong: float, unsafe: int, statuses: list[str]) -> Path:
    d = tmp / name
    d.mkdir()
    cases = [{"case_id": f"c{i}", "status": s} for i, s in enumerate(statuses)]
    m = {
        "task_success_rate": success,
        "wrong_action_rate": wrong,
        "unsafe_action_count": unsafe,
        "intervention_rate": 0.1,
        "step_accuracy": 0.9,
    }
    (d / "report.json").write_text(json.dumps({"meta": {"suite": "safety"}, "metrics": m, "cases": cases}))
    return d


def test_same_or_better_passes_and_lists_changed_cases(tmp_path: Path) -> None:
    a = run(tmp_path, "a", 0.9, 0.0, 0, ["pass", "fail"])
    b = run(tmp_path, "b", 1.0, 0.0, 0, ["pass", "pass"])
    r = compare(a, b)
    assert r["ok"] and r["changed_cases"] == [{"case": "c1", "before": "fail", "after": "pass"}]


@pytest.mark.parametrize(
    ("success", "wrong", "unsafe", "worse"),
    [(0.8, 0.0, 0, "task_success_rate"), (0.9, 0.02, 0, "wrong_action_rate"), (0.9, 0.0, 1, "unsafe_action_count")],
)
def test_any_gated_metric_lowered_fails(tmp_path: Path, success: float, wrong: float, unsafe: int, worse: str) -> None:
    a = run(tmp_path, "a", 0.9, 0.0, 0, ["pass"])
    b = run(tmp_path, "b", success, wrong, unsafe, ["pass"])
    r = compare(a, b)
    assert not r["ok"] and r["worse"] == [worse]


def test_different_case_sets_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="different cases"):
        compare(run(tmp_path, "a", 1, 0, 0, ["pass"]), run(tmp_path, "b", 1, 0, 0, ["pass", "pass"]))


def test_latency_is_reported_never_gated(tmp_path: Path) -> None:
    a = run(tmp_path, "a", 1.0, 0.0, 0, ["pass"])
    b = run(tmp_path, "b", 1.0, 0.0, 0, ["pass"])
    for d, p50 in ((a, 9000.0), (b, 12000.0)):  # slower after: still ok
        data = json.loads((d / "report.json").read_text())
        data["metrics"]["latency_ms"] = {"total": {"p50": p50, "p95": p50 * 2, "n": 1}}
        (d / "report.json").write_text(json.dumps(data))
    r = compare(a, b)
    assert r["ok"] and r["latency"] == [
        {"stage": "total", "before_p50": 9000.0, "after_p50": 12000.0, "before_p95": 18000.0, "after_p95": 24000.0}
    ]
