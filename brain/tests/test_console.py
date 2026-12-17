"""Console / Settings / Onboarding queries (ADR-0012): runs, settings, provider checks."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from voxos_brain.config import Config, Providers, load_config
from voxos_brain.console import SPECS, ConsoleService, SettingsError, apply_changes, query_runs, settings
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.schemas.generated.ipc.config_set import ConfigChange, ConfigSet
from voxos_brain.schemas.generated.ipc.runs_query import RunsQuery

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app
from .test_task_loop import SET_NAME, form_app, runner


def test_settings_list_has_choices_ranges_and_read_only_safety_values() -> None:
    s = {x.key: x for x in settings(Config())}
    assert s["voice.language"].choices == ["auto", "hi-IN", "en-IN"] and s["voice.language"].editable
    assert s["mode"].choices == ["hybrid", "cloud"] and s["mode"].restart
    assert s["voice.tts_pace"].min == 0.5 and s["voice.tts_pace"].max == 2.0
    safety = (
        "thresholds.act_direct_p",
        "timeouts.preview_ms",
        "flags.wake_word",
        "flags.speculative_execution",
    )
    for k in safety:
        assert not s[k].editable, k
    assert s["flags.wake_word"].value is False
    assert len(s) == len(SPECS)


def test_apply_changes_writes_file_and_updates_live_config(tmp_path: Path) -> None:
    cfg = Config()
    path = tmp_path / "config.toml"
    restart = apply_changes(
        cfg, [("voice.language", "en-IN"), ("budgets.max_steps", 30), ("mode", "cloud")], path
    )
    assert cfg.voice.language == "en-IN" and cfg.budgets.max_steps == 30 and cfg.mode == "cloud"
    assert restart == ["mode"]
    on_disk = load_config(path)
    assert on_disk.voice.language == "en-IN" and on_disk.mode == "cloud"
    assert oct(path.stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(
    "change,why",
    [
        (("thresholds.act_direct_p", 0.5), "can't be changed"),
        (("flags.wake_word", True), "can't be changed"),
        (("no.such", 1), "can't be changed"),
        (("voice.language", "fr-FR"), "voice.language"),
        (("budgets.max_steps", 0), "between"),
        (("voice.earcons", "yes"), "wrong type"),
        (("budgets.max_steps", True), "wrong type"),
    ],
)
def test_apply_changes_refuses_and_writes_nothing(tmp_path: Path, change: tuple[str, Any], why: str) -> None:
    cfg = Config()
    path = tmp_path / "config.toml"
    with pytest.raises(SettingsError, match=why):
        apply_changes(cfg, [("voice.earcons", False), change], path)
    assert not path.exists() and cfg.voice.earcons is True  # all or nothing


async def test_runs_query_from_a_real_task(voxos_home: Path) -> None:
    app = form_app()
    store = TaskStore(voxos_home / "tasks.db")
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"), store=store)
        res = await r.run("Fill name Asha")
    store.close()
    out = query_runs(voxos_home / "tasks.db", task_id=res.task_id)
    assert [x.task_id for x in out.runs] == [res.task_id]
    row = out.runs[0]
    assert row.status == "done" and row.title == "Fill name Asha" and row.verified_steps == 1
    assert out.stats.today == 1 and out.stats.week_done == 1 and out.stats.week_success_rate == 1.0
    assert out.stats.needs_you == 0 and out.stats.week_median_done_s is not None
    assert out.detail is not None and out.detail.steps and "verified" in out.detail.steps[0]
    assert out.detail.steps_used == 1


def test_runs_query_without_a_database(tmp_path: Path) -> None:
    out = query_runs(tmp_path / "missing.db")
    assert out.runs == [] and out.stats.week_success_rate is None


class Conn:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))


class Srv:
    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}

    def on(self, t: str, h: Any) -> None:
        self.handlers[t] = h


async def test_service_replies_with_reply_to(tmp_path: Path) -> None:
    srv, conn = Srv(), Conn()
    cfg = Config()
    ConsoleService(srv, cfg, home=tmp_path, cfg_path=tmp_path / "config.toml")  # type: ignore[arg-type]

    async def ask(t: str, payload: Any) -> dict[str, Any]:
        await srv.handlers[t](SimpleNamespace(id="m1", payload=payload), conn)
        msg = conn.sent[-1]
        assert msg["reply_to"] == "m1"
        return msg

    got = await ask("runs.query", RunsQuery())
    assert got["type"] == "runs.result" and got["payload"]["runs"] == []
    got = await ask("config.get", None)
    assert got["type"] == "config.result" and any(s["key"] == "mode" for s in got["payload"]["settings"])
    got = await ask("config.set", ConfigSet(changes=[ConfigChange(key="voice.speak", value="never")]))
    assert "error" not in got["payload"] and cfg.voice.speak == "never"
    assert tomllib.loads((tmp_path / "config.toml").read_text())["voice"]["speak"] == "never"
    gap = ConfigChange(key="thresholds.ambiguity_gap", value=0.5)
    got = await ask("config.set", ConfigSet(changes=[gap]))
    assert "can't be changed" in got["payload"]["error"] and cfg.thresholds.ambiguity_gap == 0.05


@pytest.mark.parametrize(
    ("selector", "detail"),
    [("laya", "loads on the first command"), ("none", "not installed: the second opinion decides")],
)
async def test_provider_check_without_keys_reports_missing_and_never_loads_laya(
    tmp_path: Path, selector: Any, detail: str
) -> None:
    srv = Srv()
    cfg = Config(providers=Providers(selector=selector))
    svc = ConsoleService(srv, cfg, home=tmp_path, cfg_path=tmp_path / "c.toml")  # type: ignore[arg-type]
    st = await svc.check_providers()
    by = {c.component.value: c for c in st.components}
    assert set(by) == {"planner", "second_opinion", "selector", "stt", "tts"}
    assert not by["planner"].healthy and "missing_key" in (by["planner"].detail or "")
    assert not by["stt"].healthy and by["selector"].detail == detail
