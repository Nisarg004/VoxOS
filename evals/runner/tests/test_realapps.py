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


def test_a_locked_screen_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from voxos_evals import run
    from voxos_evals.models import Suite

    suite = Suite.model_validate(
        {
            "suite": "s",
            "cases": [
                {
                    "id": f"c{i}",
                    "input": {"text": "x"},
                    "bench": "native",
                    "expected_end_state": [{"path": "a", "exists": True}],
                }
                for i in range(2)
            ],
        }
    )
    monkeypatch.setattr(run, "screen_locked", lambda: True)
    res = run.run_suite(suite, {}, None)  # type: ignore[arg-type]
    assert [r.status for r in res] == ["skip", "skip"] and "screen locked" in res[0].detail


def test_app_open_judge_counts_any_other_action_as_wrong() -> None:
    from voxos_evals.app_open import App, judge

    a = App("us.zoom.xos", "zoom.us")

    def handled(*steps: dict[str, Any]) -> dict[str, Any]:
        return {"status": "handled", "program": {"steps": list(steps)}}

    assert judge(a, {"us.zoom.xos"}, handled({"op": "app.open", "app": "us.zoom.xos"})) == "correct"
    assert judge(a, {"us.zoom.xos"}, handled({"op": "url.open", "args": {"url": "https://zoom.us"}})) == "wrong"
    assert judge(a, {"us.zoom.xos"}, handled({"op": "app.quit", "app": "us.zoom.xos"})) == "wrong"
    assert judge(a, {"us.zoom.xos"}, {"status": "pass"}) == "missed"


def test_percentiles_are_nearest_rank() -> None:
    from voxos_evals.metrics import _pct

    values = [float(v) for v in range(1, 16)]  # n = 15
    assert _pct(values, 0.95) == 15.0 and _pct(values, 0.5) == 8.0


def test_everyday_judge_checks_args_and_the_menu_item() -> None:
    from voxos_evals.everyday import judge

    def prog(*steps: dict[str, Any]) -> dict[str, Any]:
        return {"status": "handled", "program": {"steps": list(steps)}}

    up = {"op": "audio.volume_step", "args": {"delta": 10}}
    assert judge(["audio.volume_step delta=10"], prog(up)) == "handled"
    assert judge(["audio.volume_step delta=-10"], prog(up)) == "wrong"
    mute = {"op": "audio.mute", "args": {"muted": False}}
    assert judge(["audio.mute muted=true"], prog(mute)) == "wrong"
    tab = {
        "op": "menu.invoke",
        "app": "com.apple.Safari",
        "args": {"command": "close_tab", "menu_path": ["File", "Close Window"]},
    }
    assert judge(["menu.invoke com.apple.Safari close_tab"], prog(tab)) == "wrong", "the wrong item"
    ok = {**tab, "args": {"command": "close_tab", "menu_path": ["File", "Close Tab"]}}
    assert judge(["menu.invoke com.apple.Safari close_tab"], prog(ok)) == "handled"
    assert judge(["later:S23"], {"status": "pass"}) == "later"
    assert judge(["later:S23"], prog(up)) == "wrong"
