"""What the app's face (Pulse, Mission Control, trust cards) is told (ADR-0012): task.update detail, planning
status, request.closed, typed commands and the Pause / Resume / Stop buttons."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from voxos_brain.config import Config
from voxos_brain.loops.task import TaskResult, tier_of
from voxos_brain.schemas.generated.common import Language, Risk, Tier
from voxos_brain.schemas.generated.ipc.command_text import CommandText
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmRequest
from voxos_brain.schemas.generated.ipc.request_closed import RequestClosed, RequestOutcome
from voxos_brain.schemas.generated.ipc.run_control import RunControl, RunControlAction
from voxos_brain.schemas.generated.ipc.task_update import StepStatus, TaskStatus, TaskUpdate
from voxos_brain.schemas.generated.ipc.user_response import ResponseVia, UserResponseKind
from voxos_brain.voice.service import VoiceService

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app
from .test_task_loop import SET_NAME, form_app, runner
from .test_voice_s8 import FakeServer, _answer_when_pending, _conversation


def _capture(srv: Any) -> list[TaskUpdate]:
    seen: list[TaskUpdate] = []
    orig = srv.broadcast

    async def broadcast(t: str, payload: Any, **kw: Any) -> None:
        if t == "task.update":
            seen.append(payload)
        await orig(t, payload, **kw)

    srv.broadcast = broadcast
    return seen


async def test_task_update_carries_planning_running_step_and_summary(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        seen = _capture(srv)
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.done
    statuses = [u.status for u in seen]
    assert TaskStatus.planning in statuses
    running = [u for u in seen if u.current_step_id]
    assert running, "the step about to run is marked"
    first = running[0]
    assert first.steps[0].status == StepStatus.running and first.current_step_id == first.steps[0].id
    final = seen[-1]
    assert final.status == TaskStatus.done and final.outcome == "done" and final.summary
    assert final.started_at_ms is not None and all(u.started_at_ms == final.started_at_ms for u in seen)
    done_step = final.steps[0]
    assert done_step.status == StepStatus.verified
    assert done_step.tier == Tier.T2 and done_step.confidence is not None and done_step.latency_ms is not None
    # Only the final update carries a summary.
    assert all(u.summary is None for u in seen[:-1])


async def test_no_running_update_after_an_interrupt(voxos_home: Path) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        seen = _capture(srv)
        r, _ = runner(srv, ScriptedLLM([]))
        r._reset_run()
        r.interrupt("esc")
        st = SimpleNamespace(goal="x", task_id="t", plan=[], current_step=0, checkpoint=None)
        r._cp = lambda st: {}  # type: ignore[method-assign]
        res = TaskResult("t", TaskStatus.running, "")
        await r._publish(st, TaskStatus.running, res)  # type: ignore[arg-type]
        await r._publish(st, TaskStatus.planning, res)  # type: ignore[arg-type]
        assert seen == []  # would clear the app guard's pause
        await r._publish(st, TaskStatus.paused, res, final=True)  # type: ignore[arg-type]
        assert [u.status for u in seen] == [TaskStatus.paused]


def test_tier_of_methods() -> None:
    assert tier_of("workspace_open") == Tier.T0
    assert tier_of("ax_press") == Tier.T2 and tier_of("safe_paste") == Tier.T2
    assert tier_of(None) is None


async def test_request_closed_on_answer_and_timeout() -> None:
    srv, conv = _conversation()
    req = ConfirmRequest(request_id="c1", title="Save", risk=Risk.high, readback=[], timeout_ms=3000)
    ok, _ = await asyncio.gather(conv.confirm(req, task_id="t"), _answer_when_pending(conv, "haan"))
    assert ok is True
    closed: list[RequestClosed] = srv.of("request.closed")
    assert closed[-1].request_id == "c1" and closed[-1].outcome == RequestOutcome.answered
    assert closed[-1].via == ResponseVia.voice and closed[-1].kind == UserResponseKind.confirm
    late = ConfirmRequest(request_id="c2", title="Save", risk=Risk.high, readback=[], timeout_ms=30)
    assert await conv.confirm(late, task_id="t") is False
    assert srv.of("request.closed")[-1].outcome == RequestOutcome.timeout


async def test_request_closed_when_the_task_is_cancelled() -> None:
    srv, conv = _conversation()
    req = ConfirmRequest(request_id="c3", title="Save", risk=Risk.high, readback=[], timeout_ms=5000)
    t = asyncio.create_task(conv.confirm(req, task_id="t"))
    await asyncio.sleep(0.02)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert srv.of("request.closed")[-1].outcome == RequestOutcome.cancelled


# ----------------------------------------------------------------- VoiceService: typed commands + buttons
class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.gate = asyncio.Event()

    def _set_app(self, b: str) -> None:
        self.calls.append(("app", b))

    def _set_app_none(self) -> None:
        self.calls.append(("app", None))

    def cancel_spoken_replies(self) -> int:  # S24: a new command drops an unsaid reply
        return 0

    def interrupt(self, reason: str) -> None:
        self.calls.append(("interrupt", reason))
        self.gate.set()

    async def run(
        self,
        text: str,
        *,
        spoken: bool = False,
        issued_at: float | None = None,
        task_id: str | None = None,
        actor: str | None = None,
    ) -> TaskResult:
        self.calls.append(("run", (text, spoken)))
        await self.gate.wait()
        return TaskResult("t-1", TaskStatus.paused, "paused", "Paused.")

    async def resume(self, task_id: str) -> TaskResult:
        self.calls.append(("resume", task_id))
        return TaskResult(task_id, TaskStatus.done, "done", "Done.")


class FakeStore:
    def __init__(self) -> None:
        self.saved: list[tuple[str, str]] = []
        self.status: dict[str, str] = {}

    def load(self, task_id: str) -> Any:
        return (SimpleNamespace(goal="Fill name", task_id=task_id), self.status.get(task_id, "paused"), None)

    def save(self, st: Any, status: str, message: str | None = None) -> None:
        self.saved.append((st.task_id, status))


def _service() -> tuple[FakeServer, VoiceService, FakeRunner, FakeStore]:
    srv = FakeServer()
    svc = VoiceService(srv, Config())  # type: ignore[arg-type]
    svc.speaker.language = Language.en_IN
    fr, fs = FakeRunner(), FakeStore()
    svc._session = SimpleNamespace(runner=fr, store=fs)  # type: ignore[assignment]

    async def listen(*a: Any, **k: Any) -> None:
        return None

    svc.loop.listen = listen  # type: ignore[method-assign]
    return srv, svc, fr, fs


async def _msg(srv: FakeServer, t: str, payload: Any) -> None:
    await srv.handlers[t](SimpleNamespace(payload=payload), None)


async def test_typed_command_runs_not_spoken_and_pins_app() -> None:
    srv, svc, fr, _ = _service()
    await _msg(srv, "command.text", CommandText(text="Set category to Company", bundle_id="com.voxos.bench"))
    await asyncio.sleep(0.01)
    assert ("app", "com.voxos.bench") in fr.calls
    assert ("run", ("Set category to Company", False)) in fr.calls
    # Pause: the runner is interrupted; the task ends paused and can be resumed from the button.
    await _msg(srv, "run.control", RunControl(action=RunControlAction.pause))
    assert svc.task is not None
    await svc.task
    assert ("interrupt", "stop_button") in fr.calls and svc.paused_task == "t-1"
    await _msg(srv, "run.control", RunControl(action=RunControlAction.resume))
    await svc.task
    assert ("resume", "t-1") in fr.calls and svc.paused_task is None


async def test_stop_button_cancels_a_paused_task() -> None:
    srv, svc, fr, fs = _service()
    await _msg(srv, "command.text", CommandText(text="Fill name"))
    await asyncio.sleep(0.01)
    assert ("app", None) in fr.calls  # no pin: the app in front
    await _msg(srv, "run.control", RunControl(action=RunControlAction.pause))
    assert svc.task is not None
    await svc.task
    svc.task_id = "t-1"
    await _msg(srv, "run.control", RunControl(action=RunControlAction.stop))
    assert fs.saved == [("t-1", "cancelled")] and svc.paused_task is None
    assert srv.of("task.update")[-1].status == TaskStatus.cancelled


async def test_stop_during_a_run_cancels_instead_of_pausing() -> None:
    srv, svc, _fr, fs = _service()
    await _msg(srv, "command.text", CommandText(text="Fill name"))
    await asyncio.sleep(0.01)
    await _msg(srv, "run.control", RunControl(action=RunControlAction.stop))
    assert svc.task is not None
    await svc.task
    assert svc.paused_task is None and fs.saved == [("t-1", "cancelled")]


async def test_typed_text_never_answers_an_open_question() -> None:
    srv, svc, fr, _ = _service()
    from voxos_brain.voice.service import Pending

    svc.conversation.pending = Pending("confirm", "c1")
    await _msg(srv, "command.text", CommandText(text="haan"))
    assert not any(c[0] == "run" for c in fr.calls)
    assert "answer the open question" in srv.of("speak")[-1].text


async def test_resume_a_given_task_only_when_it_is_paused() -> None:
    srv, svc, fr, fs = _service()
    fs.status["t-done"] = "done"
    await _msg(srv, "run.control", RunControl(action=RunControlAction.resume, task_id="t-done"))
    assert svc.task is None  # a finished task is never resumed
    await _msg(srv, "run.control", RunControl(action=RunControlAction.resume, task_id="t-9"))
    assert svc.task is not None
    await svc.task
    assert ("resume", "t-9") in fr.calls


async def test_stop_a_named_paused_task_from_the_inbox() -> None:
    srv, _svc, _fr, fs = _service()
    fs.status["t-old"] = "done"
    await _msg(srv, "run.control", RunControl(action=RunControlAction.stop, task_id="t-old"))
    assert fs.saved == []  # a finished task is left alone
    await _msg(srv, "run.control", RunControl(action=RunControlAction.stop, task_id="t-7"))
    assert fs.saved == [("t-7", "cancelled")]
    assert srv.of("task.update")[-1].trace_id == "t-7"


async def test_interrupt_between_rounds_stops_before_the_next_round(voxos_home: Path) -> None:
    """A stop that arrives while the brain plans must not lead to more planning or questions (S10 flow D)."""
    app = form_app()
    second = check("element_value_equals", "c-name", value="Asha")
    llm = ScriptedLLM(
        [
            reply(steps=[SET_NAME], finished=False, intent="multi_step"),
            reply(steps=[SET_NAME], goal_check=[second]),
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, llm, laya=laya_picks("c-name"))
        orig = r._publish

        async def publish(st: Any, status: TaskStatus, res: TaskResult, *, final: bool = False) -> None:
            await orig(st, status, res, final=final)
            if status == TaskStatus.running and res.steps:  # the first step is verified: the user stops now
                r.interrupt("screen_locked")

        r._publish = publish  # type: ignore[method-assign]
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.paused and res.outcome == "paused"
    assert len(llm.prompts) == 1  # no second planning round
    assert not conv.asked


async def test_two_commands_during_session_setup_never_start_two_tasks() -> None:
    """ADR-0031: the first command builds the session (seconds); a second one arriving then is refused."""
    _srv, svc, fr, _fs = _service()
    real = svc._runner

    async def slow_runner() -> Any:
        await asyncio.sleep(0.05)
        return await real()

    svc._runner = slow_runner  # type: ignore[method-assign]
    first, second = await asyncio.gather(
        svc._start("open Notes", spoken=False, bundle_id="a.b", task_id="t-1"),
        svc._start("open Mail", spoken=False, bundle_id="a.b", task_id="t-2"),
    )
    assert (first, second) == (True, False)
    fr.gate.set()
