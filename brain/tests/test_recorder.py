"""Run recorder + replay timeline (PRD §8, ADR-0019): when runs are recorded, what the audit log keeps about
the file, the handoff pause, and the timeline the replay player steps through."""

from __future__ import annotations

import json
from pathlib import Path

from voxos_brain.config import Config, Flags, Recorder
from voxos_brain.console import runs_with_replay
from voxos_brain.loops.session import PolicyConversation
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.recorder import RunRecorder, replay, sha256_file, timeline

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app, step
from .test_task_loop import SET_NAME, form_app, runner


def rec_cfg(*, runs: bool = True, batches: bool = True) -> Config:
    return Config(flags=Flags(run_recorder=runs), recorder=Recorder(batches=batches))


def setup(r, home: Path, cfg: Config) -> AuditLog:  # type: ignore[no-untyped-def]
    audit = AuditLog(home / "audit.db")
    r.audit = audit
    r.recorder = RunRecorder(r.server, cfg, home, audit)
    return audit


async def test_opted_in_run_is_recorded_and_audited(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        audit = setup(r, voxos_home, rec_cfg())
        res = await r.run("Fill name Asha", task_id="t-rec1")
    assert res.status == TaskStatus.done
    assert [x["action"] for x in app.records] == ["start", "stop"]
    start = app.records[0]
    assert start["path"] == str(voxos_home / "recordings" / "t-rec1.mov")
    assert start["fps"] == 10 and start["max_width"] == 1920
    kinds = [x.kind for x in audit.records(task_id="t-rec1")]
    # Started after the command (the app is bound), stopped after the end record (the video covers the run).
    assert kinds == ["command", "recording_start", "plan", "step", "end", "recording"]
    done = next(x for x in audit.records(task_id="t-rec1") if x.kind == "recording")
    movie = voxos_home / "recordings" / "t-rec1.mov"
    assert done.data["sha256"] == sha256_file(movie) and done.data["file"] == "t-rec1.mov"
    assert done.data["started_ms"] == 1_000 and done.data["frames"] == 42
    step_rec = next(x for x in audit.records(task_id="t-rec1") if x.kind == "step")
    assert step_rec.data["started_ms"] <= step_rec.ts_ms
    assert audit.verify().ok
    audit.close()


async def test_runs_are_not_recorded_unless_opted_in(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        audit = setup(r, voxos_home, rec_cfg(runs=False))
        await r.run("Fill name Asha", task_id="t-rec2")
    assert app.records == []
    assert "recording_start" not in [x.kind for x in audit.records()]
    assert Config().flags.run_recorder is False and Config().recorder.batches is True  # PRD §8 defaults
    audit.close()


async def test_refused_recording_never_stops_the_run(voxos_home: Path) -> None:
    app = form_app()
    app.record_refusal = "Screen Recording permission is needed to record runs"
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        audit = setup(r, voxos_home, rec_cfg())
        res = await r.run("Fill name Asha", task_id="t-rec3")
    assert res.status == TaskStatus.done
    assert [x["action"] for x in app.records] == ["start"]  # no stop for a recording that never began
    failed = next(x for x in audit.records(task_id="t-rec3") if x.kind == "recording_failed")
    assert "permission" in failed.data["error"]
    events = timeline(audit.records(task_id="t-rec3"))
    assert any(e.kind == "recording_failed" and "Not recorded" in e.label for e in events)
    audit.close()


async def test_handoff_pauses_the_recording(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[step("set_value", "c-password", check("screen_changed"), value="hunter2")],
                finished=False,
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-password"), conv=PolicyConversation(handoff_answer=False))
        audit = setup(r, voxos_home, rec_cfg())
        await r.run("Type my password hunter2", task_id="t-rec4")
    actions = [x["action"] for x in app.records]
    assert actions == ["start", "pause", "resume", "stop"]
    assert app.records[1]["reason"] == "handoff"
    done = next(x for x in audit.records(task_id="t-rec4") if x.kind == "recording")
    assert done.data["gaps"][0]["reason"] == "handoff"
    assert "hunter2" not in repr([x.data for x in audit.records()])
    audit.close()


async def test_resumed_task_records_a_new_segment(voxos_home: Path) -> None:
    (voxos_home / "recordings").mkdir(parents=True)
    (voxos_home / "recordings" / "t-rec5.mov").write_bytes(b"first segment")
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]), laya=laya_picks("c-name"))
        rec = RunRecorder(srv, rec_cfg(), voxos_home, None)
        r.recorder = rec
        await r._start_recording("t-rec5", "t-rec5")  # the first segment exists: not overwritten
        assert r._recording is None and app.records == []
        await r._start_recording("t-rec5-r1", "t-rec5")
        assert r._recording == "t-rec5-r1"
        await r._stop_recording()
    assert (voxos_home / "recordings" / "t-rec5.mov").read_bytes() == b"first segment"
    assert (voxos_home / "recordings" / "t-rec5-r1.json").exists()


async def test_console_detail_has_timeline_and_intact_recording(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        r.store = __import__("voxos_brain.memory.tasks", fromlist=["TaskStore"]).TaskStore(
            voxos_home / "tasks.db"
        )
        audit = setup(r, voxos_home, rec_cfg())
        await r.run("Fill name Asha", task_id="t-rec6")
        r.store.close()
    audit.close()
    res = runs_with_replay(voxos_home, task_id="t-rec6")
    d = res.detail
    assert d is not None and d.recording is not None and d.timeline
    assert d.recording.started_ms == 1_000 and d.recording.intact is True
    kinds = [e.kind for e in d.timeline]
    assert kinds[0] == "command" and "step" in kinds and kinds[-1] == "end"
    st = next(e for e in d.timeline if e.kind == "step")
    assert st.end_ms is not None and st.ts_ms <= st.end_ms and st.status == "verified" and st.tier == "T2"
    assert [e.ts_ms for e in d.timeline] == sorted(e.ts_ms for e in d.timeline)
    # A changed file is reported, not hidden.
    (voxos_home / "recordings" / "t-rec6.mov").write_bytes(b"edited")
    assert runs_with_replay(voxos_home, task_id="t-rec6").detail.recording.intact is False  # type: ignore[union-attr]


def test_replay_without_recording(voxos_home: Path) -> None:
    voxos_home.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(voxos_home / "audit.db")
    audit.append("command", {"text": "hi"}, task_id="t-x")
    audit.append(
        "step", {"goal": "Click Save", "outcome": "verified", "latency_ms": {"step": 400}}, task_id="t-x"
    )
    audit.close()
    events, rec = replay(voxos_home, "t-x")
    assert rec is None
    st = next(e for e in events if e.kind == "step")
    # Older step records have no started_ms: the start is the end minus the step's latency.
    assert st.end_ms is not None and st.end_ms - st.ts_ms == 400


def test_unreadable_sidecar_is_no_recording(voxos_home: Path) -> None:
    d = voxos_home / "recordings"
    d.mkdir(parents=True)
    (d / "t-y.mov").write_bytes(b"x")
    (d / "t-y.json").write_text("{not json")
    assert replay(voxos_home, "t-y")[1] is None
    (d / "t-y.json").write_text(json.dumps({"run_id": "t-y", "state": "stopped"}))  # no started_ms
    assert replay(voxos_home, "t-y")[1] is None
