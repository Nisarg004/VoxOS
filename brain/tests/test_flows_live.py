"""Phase 4 flow recordings (opt-in: VOXOS_LIVE_FLOWS=1, needs `make app`).

Each flow runs the real brain (`VoiceService` → `TaskRunner`, typed command over IPC) and the real VoxOS
app with `--attach-brain --face-only --face-record <dir>`: the app's face receives every message and records
what it showed (journal + rendered frames); a scripted user (`VOXOS_FACE_SCRIPT`) answers the cards through
the same code path as a click. The target is the test suite's fake app (`ScreenApp`) and the planner is
scripted, so the recordings show the face's behaviour on real brain traffic, not perception or planning
quality. They are not screen captures: the screen was locked while these were made (PRD gate: screen
recordings stay with the user).

Output: $VOXOS_FLOWS_OUT/<flow>/{journal.jsonl, frames/*.png} (default: a temp dir).
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from websockets.asyncio.client import connect

from voxos_brain.config import Config, Timeouts
from voxos_brain.ipc.attach import DEFAULT_APP_BINARY
from voxos_brain.ipc.codec import encode
from voxos_brain.ipc.server import BrainServer
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.schemas.generated.ipc.command_text import CommandText
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus, TaskUpdate
from voxos_brain.voice.service import VoiceService

from .fakes import El, ScreenApp, ScriptedLLM, check, laya_picks, llm_picks, reply, step
from .test_task_loop import SET_NAME, runner

pytestmark = pytest.mark.skipif(
    os.environ.get("VOXOS_LIVE_FLOWS") != "1", reason="flow recordings: VOXOS_LIVE_FLOWS=1 and make app"
)

END = {TaskStatus.done, TaskStatus.failed, TaskStatus.cancelled}


def flows_app() -> ScreenApp:
    def delete(app: ScreenApp) -> None:
        app.screens["form"] = [e for e in app.screens["form"] if e.ident != "delete"]

    return ScreenApp(
        screens={
            "form": [
                El("name", "AXTextField", title="Name", value=""),
                El("password", "AXTextField", title="Password", secure=True),
                El("delete", "AXButton", title="Delete client", on_press=delete),
            ]
        },
        screen="form",
    )


@asynccontextmanager
async def face_session(
    home: Path, out: Path, script: list[dict[str, Any]], llm: ScriptedLLM, cfg: Config, **picks: Any
) -> AsyncIterator[tuple[BrainServer, ScreenApp, list[TaskUpdate]]]:
    home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 (test setup)
    srv = BrainServer(secrets.token_hex(32), home / "ipc.json")
    await srv.start()
    seen: list[TaskUpdate] = []
    orig = srv.broadcast

    async def broadcast(t: str, payload: Any, **kw: Any) -> None:
        if t == "task.update":
            seen.append(payload)
        await orig(t, payload, **kw)

    srv.broadcast = broadcast  # type: ignore[method-assign,assignment]
    # The face connects first; the fake target app last, so perceive/act requests go to the fake app.
    proc = await asyncio.create_subprocess_exec(
        str(DEFAULT_APP_BINARY),
        "--attach-brain",
        "--face-only",
        "--face-record",
        str(out),
        env={
            **os.environ,
            "VOXOS_HOME": str(home),
            "VOXOS_FACE_SCRIPT": json.dumps(script),
            "VOXOS_PTT_HOTKEY": "off",
            "VOXOS_MIC": "off",
        },
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
    )
    await srv.wait_for_client(15)
    app = flows_app()
    app.ws = await connect(
        f"ws://127.0.0.1:{srv.port}/", additional_headers={"Authorization": f"Bearer {srv._token}"}
    )
    app_task = asyncio.create_task(app.run())
    for _ in range(100):
        if len(srv.connections) >= 2:
            break
        await asyncio.sleep(0.02)
    svc = VoiceService(srv, cfg)
    store = TaskStore(home / "tasks.db")
    r, _ = runner(srv, llm, conv=svc.conversation, store=store, config=cfg, **picks)  # type: ignore[arg-type]
    svc._session = SimpleNamespace(runner=r, store=store)  # type: ignore[assignment]

    async def listen(*a: Any, **k: Any) -> None:
        return None

    svc.loop.listen = listen  # type: ignore[method-assign]
    try:
        yield srv, app, seen
    finally:
        await asyncio.sleep(1.5)  # let the face show the end state (done flash, summary)
        app_task.cancel()
        await app.ws.close()
        await srv.stop()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            proc.terminate()
        await svc.speech.aclose()
        store.close()


async def command(app: ScreenApp, text: str) -> None:
    assert app.ws is not None
    await app.ws.send(encode("command.text", CommandText(text=text, bundle_id="com.fake")))


async def until_end(seen: list[TaskUpdate], timeout: float = 30, after: int = 0) -> TaskUpdate:
    for _ in range(int(timeout / 0.05)):
        ends = [u for u in seen[after:] if u.status in END]
        if ends:
            return ends[-1]
        await asyncio.sleep(0.05)
    raise TimeoutError(f"no end; statuses: {[u.status.value for u in seen]}")


def out_dir() -> Path:
    base = os.environ.get("VOXOS_FLOWS_OUT")
    return Path(base) if base else Path(tempfile.mkdtemp(prefix="voxos-flows-"))


def journal(out: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (out / "journal.jsonl").read_text().splitlines() if x.strip()]


def pulses(j: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for e in j:
        if not out or out[-1] != e["pulse"]:
            out.append(e["pulse"])
    return out


CFG: Callable[[], Config] = lambda: Config(timeouts=Timeouts(preview_ms=700, confirm_ms=20000))  # noqa: E731
GOAL = [check("element_value_equals", "c-name", value="Asha")]


async def run_flow(
    name: str, script: list[dict[str, Any]], llm: ScriptedLLM, text: str, **picks: Any
) -> tuple[list[dict[str, Any]], TaskUpdate, ScreenApp]:
    out = out_dir() / name
    shutil.rmtree(out, ignore_errors=True)
    home = Path(tempfile.mkdtemp(prefix="voxos-flow-home-"))
    async with face_session(home, out, script, llm, CFG(), **picks) as (_srv, app, seen):
        await command(app, text)
        end = await until_end(seen)
    shutil.rmtree(home, ignore_errors=True)
    return journal(out), end, app


async def test_flow_b_everyday_command() -> None:
    llm = ScriptedLLM([reply(steps=[SET_NAME], goal_check=GOAL)])
    j, end, app = await run_flow("B_everyday", [], llm, "Name mein Asha likho", laya=laya_picks("c-name"))
    assert end.status == TaskStatus.done and app.find("name").value == "Asha"  # type: ignore[union-attr]
    p = pulses(j)
    assert "planning" in p and "acting" in p and "done" in p and p.index("planning") < p.index("acting")
    assert any("summary" in e for e in j)


async def test_flow_c_risky_action_confirmed() -> None:
    delete = step(
        "click", "c-delete", check("element_absent", "c-delete"), risk="high", goal="Delete the client"
    )
    llm = ScriptedLLM([reply(steps=[delete], goal_check=[check("element_absent", "c-delete")])])
    script = [{"on": "confirm", "do": "confirm", "delay_ms": 1200}]
    j, end, app = await run_flow(
        "C_risky_confirm",
        script,
        llm,
        "Is client ko delete karo",
        laya=laya_picks("c-delete"),
        jev=llm_picks("c-delete"),
    )
    assert end.status == TaskStatus.done and app.find("delete") is None
    p = pulses(j)
    assert "needs_you" in p and p.index("needs_you") < p.index("done")
    assert any(e.get("prompt", "").startswith("confirm:") for e in j)
    assert any(e["event"].startswith("request.closed") and "answered" in e["event"] for e in j)


async def test_flow_c_risky_action_declined() -> None:
    delete = step(
        "click", "c-delete", check("element_absent", "c-delete"), risk="high", goal="Delete the client"
    )
    llm = ScriptedLLM([reply(steps=[delete], finished=False)])
    script = [{"on": "confirm", "do": "cancel", "delay_ms": 1200}]
    j, end, app = await run_flow(
        "C_risky_decline",
        script,
        llm,
        "Is client ko delete karo",
        laya=laya_picks("c-delete"),
        jev=llm_picks("c-delete"),
    )
    assert end.status == TaskStatus.cancelled and app.find("delete") is not None
    assert "stopped" in pulses(j)


async def test_flow_d_handoff_then_continue() -> None:
    pw = step(
        "set_value", "c-password", check("element_exists", "c-password"), value="hunter2", goal="Password"
    )
    # After the handoff the brain plans again on fresh state: the planner then says it is done.
    llm = ScriptedLLM(
        [
            reply(steps=[SET_NAME, pw], goal_check=GOAL),
            reply(status="done", message="Name filled; you set the password.", goal_check=GOAL),
        ]
    )
    script = [{"on": "handoff", "do": "handoff_done", "delay_ms": 1500}]
    j, end, app = await run_flow(
        "D_handoff", script, llm, "Naam Asha aur password daalo", laya=laya_picks(None)
    )
    assert end.status == TaskStatus.done
    assert not any(a["action"].get("value") == "hunter2" for a in app.acts)
    assert any(e.get("prompt", "").startswith("handoff:") for e in j)
    assert "needs_you" in pulses(j)


async def test_flow_h_pause_and_resume() -> None:
    llm = ScriptedLLM([reply(steps=[SET_NAME], goal_check=GOAL), reply(steps=[SET_NAME], goal_check=GOAL)])
    script = [
        {"on": "acting", "do": "pause", "once": True, "delay_ms": 100},
        {"on": "paused", "do": "resume", "once": True, "delay_ms": 1500},
    ]
    j, end, app = await run_flow(
        "H_interrupt_resume", script, llm, "Name mein Asha likho", laya=laya_picks("c-name")
    )
    statuses = [e.get("run_status") for e in j]
    assert "paused" in statuses, statuses
    assert end.status == TaskStatus.done and app.find("name").value == "Asha"  # type: ignore[union-attr]
    p = pulses(j)
    assert "stopped" in p and p.index("stopped") < len(p) - 1 and p[-1] in ("done", "idle")


async def test_flow_i_cloud_down_stops_with_explanation() -> None:
    err = ProviderError("openrouter", ErrorKind.unavailable, "network down", retry_after_s=0.01)
    llm = ScriptedLLM([err, err])
    j, end, app = await run_flow("I_cloud_down", [], llm, "Name mein Asha likho")
    assert end.status == TaskStatus.failed and end.outcome == "cloud_failed" and not app.acts
    assert any(e.get("degraded") for e in j), "badge shows the planner is down"
    assert any("summary" in e for e in j)
