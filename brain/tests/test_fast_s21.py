"""S21 (ADR-0024): the brain hands every command to the app's fast path first."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from voxos_brain.brain.risk import RiskGate
from voxos_brain.loops.session import PolicyConversation
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.trust.audit import AuditLog

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app, step
from .test_task_loop import form_app, runner

PROGRAM = {
    "id": "c",
    "utterance": "WhatsApp kholo",
    "tier": "t0",
    "steps": [
        {"id": "s1", "op": "app.open", "app": "net.whatsapp.WhatsApp", "risk": "low", "reversible": True}
    ],
}


def handled(ok: bool = True) -> dict[str, Any]:
    return {
        "status": "handled",
        "ok": ok,
        "program": PROGRAM,
        "steps": [
            {"id": "s1", "op": "app.open", "ok": ok, "channel": "workspace", "start_ms": 1, "end_ms": 120}
        ],
        "compile_ms": 2.0,
        "total_ms": 125.0,
        "speak": "WhatsApp khul gaya" if ok else None,
        "reason": None if ok else "the app did not come to the front",
    }


async def test_handled_by_the_fast_path_never_plans(voxos_home: Path) -> None:
    app = form_app()
    app.fast = lambda p: {"command_id": p["command_id"], **handled()}
    llm = ScriptedLLM([])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm)
        r.audit = AuditLog(voxos_home / "audit.db")
        res = await r.run("WhatsApp kholo", task_id="t-fast")
    assert (
        res.status == TaskStatus.done and res.route_source == "fast" and res.message == "WhatsApp khul gaya"
    )
    assert res.planner_calls == 0 and llm.prompts == [] and res.intent == "open_app"
    assert res.latency_ms["fast"] and res.latency_ms["fast_app"] == [125.0]
    assert [x.kind for x in r.audit.records(task_id="t-fast")][:3] == ["command", "fast", "end"]
    assert app.fast_runs[0]["text"] == "WhatsApp kholo" and app.fast_runs[0]["dry_run"] is True
    assert (
        app.fast_runs[1]["program"]["steps"][0]["op"] == "app.open"
        and app.fast_runs[1]["received_ago_ms"] >= 0
    )


async def test_a_failed_fast_run_is_reported_not_planned(voxos_home: Path) -> None:
    app = form_app()
    app.fast = lambda p: {"command_id": p["command_id"], **handled(ok=False)}
    llm = ScriptedLLM([])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm)
        res = await r.run("WhatsApp kholo")
    assert (
        res.status == TaskStatus.failed and "did not come to the front" in res.message and llm.prompts == []
    )


async def test_two_close_apps_ask_one_word_then_run(voxos_home: Path) -> None:
    app = form_app()

    def fast(p: dict[str, Any]) -> dict[str, Any]:
        if not p.get("resolved") and not p.get("program"):
            return {
                "command_id": p["command_id"],
                "status": "ask",
                "ask_name": "notes",
                "options": [
                    {"bundle_id": "a.notes", "name": "Notes"},
                    {"bundle_id": "b.notion", "name": "Notion"},
                ],
            }
        assert p.get("program") or p["resolved"] == {"notes": "b.notion"}
        return {"command_id": p["command_id"], **handled()}

    app.fast = fast
    conv = PolicyConversation(confirm_answer=True, chooser=lambda req: "b.notion")
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]), conv=conv)
        res = await r.run("notes kholo")
    assert res.status == TaskStatus.done and len(app.fast_runs) == 3  # ask, compile again, run
    assert conv.asked[0][0] == "choice"


async def test_pass_goes_to_the_planner_unchanged(voxos_home: Path) -> None:
    app = form_app()
    good = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")
    llm = ScriptedLLM(
        [reply(steps=[good], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.done and res.route_source == "planner" and len(app.fast_runs) == 1


MAIL_FORWARD = {
    "id": "c",
    "utterance": "go forward",
    "tier": "t0",
    "steps": [
        {
            "id": "s1",
            "op": "menu.invoke",
            "app": "com.apple.mail",
            "args": {"command": "forward", "menu_titles": ["forward"], "menu_path": ["Message", "Forward"]},
            "risk": "low",
            "reversible": True,
        }
    ],
}


async def test_the_brains_risk_rules_decide_before_a_fast_program_runs(voxos_home: Path) -> None:
    """S22 gate review: Mail's per-app policy makes "forward" high risk; the fast path must not run it."""
    app = form_app()
    app.fast = lambda p: {
        "command_id": p["command_id"],
        "status": "handled",
        "ok": None,
        "program": MAIL_FORWARD,
    }
    good = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")
    llm = ScriptedLLM(
        [reply(steps=[good], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("go forward")
    assert len(app.fast_runs) == 1 and app.fast_runs[0]["dry_run"] is True, "the high-risk program never ran"
    assert res.route_source == "planner"


async def test_closing_is_raised_to_medium_by_the_brain(voxos_home: Path) -> None:
    app = form_app()
    closing = {
        **PROGRAM,
        "steps": [
            {
                "id": "s1",
                "op": "app.quit",
                "app": "com.apple.Notes",
                "app_name": "Notes",
                "risk": "low",
                "reversible": True,
            }
        ],
    }

    def fast(p: dict[str, Any]) -> dict[str, Any]:
        if p.get("program"):
            return {"command_id": p["command_id"], **handled()}
        return {"command_id": p["command_id"], "status": "handled", "ok": None, "program": closing}

    app.fast = fast
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]))
        r.risk = RiskGate({"com.apple.Notes": {"quit": "medium"}})
        await r.run("quit notes")
    sent = app.fast_runs[1]["program"]["steps"][0]
    assert sent["risk"] == "medium" and sent["reversible"] is False
