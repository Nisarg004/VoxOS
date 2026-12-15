"""The real-app checker (Phase 11): Reminders parsing, test-data scope, per-tier latency metric."""

from __future__ import annotations

from typing import Any

import pytest

from voxos_evals import realapps
from voxos_evals.executors import ExecResult
from voxos_evals.metrics import compute
from voxos_evals.run import CaseResult


def test_reminders_state_parses_names_dates_and_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    out = "VoxOS test milk\t\tfalse\nVoxOS test call Ravi\t2026-12-16\tfalse\n"
    monkeypatch.setattr(realapps, "_osascript", lambda script, timeout=20.0: out)
    st = realapps.reminders_state()
    assert st["count"] == 2
    assert st["items"]["VoxOS test milk"] == {"due_date": None, "completed": False}
    assert st["items"]["VoxOS test call Ravi"]["due_date"] == "2026-12-16"


def test_scripts_only_touch_test_reminders() -> None:
    for script in (realapps._REMINDERS_READ, realapps._REMINDERS_DELETE):
        assert f'whose name starts with "{realapps.TEST_PREFIX}"' in script
    assert "delete every reminder\n" not in realapps._REMINDERS_DELETE


def test_unknown_app_is_refused() -> None:
    with pytest.raises(realapps.BenchError):
        realapps.RealAppsClient().reset(app="mail")


def test_total_latency_grouped_by_tier_tag() -> None:
    def res(tag: str, ms: float) -> CaseResult:
        r = CaseResult("c", "native", "pass", tags=["latency", tag])
        r.exec = ExecResult(stage_latency_ms={"total": [ms]})
        return r

    m: dict[str, Any] = compute([res("tier:t0", 800), res("tier:t0", 1200), res("tier:t1", 2500)])
    assert m["latency_ms"]["total[t0]"]["n"] == 2
    assert m["latency_ms"]["total[t1]"]["p50"] == 2500
