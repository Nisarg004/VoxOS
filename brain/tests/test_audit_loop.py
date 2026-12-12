"""The task loop writes the audit trail (PRD §8): command, plan, each step, confirmations, end; redacted."""

from __future__ import annotations

from pathlib import Path

from voxos_brain.loops.session import PolicyConversation
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.trust.audit import AuditLog

from .fakes import ScriptedLLM, check, laya_picks, llm_picks, reply, serve_app, step
from .test_task_loop import SET_NAME, form_app, runner


async def test_verified_run_is_audited_in_order(voxos_home: Path) -> None:
    audit = AuditLog(voxos_home / "audit.db")
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, form_app()) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        r.audit = audit
        res = await r.run("Fill name Asha, mail asha@firm.in", task_id="t-a1", spoken=True)
    assert res.status == TaskStatus.done
    recs = list(audit.records(task_id="t-a1"))
    assert [x.kind for x in recs] == ["command", "plan", "step", "end"]
    cmd, plan, st, end = recs
    assert cmd.actor == "voice" and cmd.data["text"] == "Fill name Asha, mail [EMAIL]"
    assert cmd.data["mode"] == "hybrid" and cmd.data["planner"]
    assert plan.data["steps"][0]["action"] == "set_value" and plan.data["provider"]
    assert st.data["verified"] and st.data["tier"] == "T2" and st.data["decision"]["verdict"] == "act"
    assert st.data["latency_ms"] and st.data["value"] == "Asha"
    assert end.data["status"] == "done" and end.data["verified"] == 1
    assert audit.verify().ok
    audit.close()


async def test_declined_confirmation_is_audited(voxos_home: Path) -> None:
    audit = AuditLog(voxos_home / "audit.db")
    llm = ScriptedLLM(
        [
            reply(
                steps=[
                    step("click", "c-delete", check("element_absent", "c-delete"), risk="high", goal="Delete")
                ],
                finished=False,
            )
        ]
    )
    async with serve_app(voxos_home, form_app()) as srv:
        r, _ = runner(
            srv,
            llm,
            laya=laya_picks("c-delete"),
            jev=llm_picks("c-delete"),
            conv=PolicyConversation(confirm_answer=False),
        )
        r.audit = audit
        await r.run("Delete this client", task_id="t-a2")
    kinds = [x.kind for x in audit.records(task_id="t-a2")]
    assert kinds == ["command", "plan", "confirm", "step", "end"]
    confirm = next(x for x in audit.records(task_id="t-a2") if x.kind == "confirm")
    assert confirm.actor == "user" and confirm.data["confirmed"] is False
    assert confirm.data["readback"][0]["label"] == "Action"
    assert audit.verify().ok
    audit.close()


async def test_secure_field_handoff_is_audited(voxos_home: Path) -> None:
    audit = AuditLog(voxos_home / "audit.db")
    llm = ScriptedLLM(
        [
            reply(
                steps=[step("set_value", "c-password", check("screen_changed"), value="hunter2")],
                finished=False,
            )
        ]
    )
    async with serve_app(voxos_home, form_app()) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-password"))
        r.audit = audit
        await r.run("Type my password hunter2", task_id="t-a3")
    kinds = [x.kind for x in audit.records(task_id="t-a3")]
    assert "handoff" in kinds and kinds[-1] == "end"
    dumped = repr([x.data for x in audit.records(task_id="t-a3")])
    assert "hunter2" not in dumped, dumped
    cmd = next(audit.records(task_id="t-a3"))
    assert cmd.data["secret_masked"] is True
    assert audit.verify().ok
    audit.close()
