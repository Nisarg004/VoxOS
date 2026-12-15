"""TaskRunner (L2) end to end against a fake app, a scripted planner and scripted selectors."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.planner import Planner
from voxos_brain.config import Budgets, Config, Timeouts
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.session import PolicyConversation
from voxos_brain.loops.task import TaskRunner
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.providers.base import Decision, Question
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.schemas.generated.ipc.choice_request import ChoiceRequest
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

from .fakes import (
    El,
    ScreenApp,
    ScriptedLLM,
    ScriptedSelector,
    check,
    laya_picks,
    llm_picks,
    reply,
    serve_app,
    step,
)


def form_app() -> ScreenApp:
    def go_list(app: ScreenApp) -> None:
        app.screen = "list"

    def save(app: ScreenApp) -> None:
        name = app.find("name")
        app.screens["form"].append(El("saved", "AXStaticText", value=f"Saved: {name.value if name else ''}"))

    return ScreenApp(
        screens={
            "form": [
                El("nav_list", "AXRow", title="Clients", on_press=go_list),
                El("name", "AXTextField", title="Name", value=""),
                El("password", "AXTextField", title="Password", secure=True),
                El("save", "AXButton", title="Save", on_press=save),
                El("delete", "AXButton", title="Delete client"),
            ],
            "list": [El("search", "AXTextField", title="Search", value="")],
        },
        screen="form",
    )


def cfg(**budgets: Any) -> Config:
    return Config(timeouts=Timeouts(preview_ms=1), budgets=Budgets(**budgets) if budgets else Budgets())


def runner(
    srv: BrainServer,
    llm: ScriptedLLM,
    *,
    laya: Callable[[str, Question], Decision] | None = None,
    jev: Callable[[str, Question], Decision] | None = None,
    conv: PolicyConversation | None = None,
    store: TaskStore | None = None,
    config: Config | None = None,
) -> tuple[TaskRunner, PolicyConversation]:
    conv = conv or PolicyConversation(confirm_answer=True)
    r = TaskRunner(
        srv,
        config or cfg(),
        planner=Planner(llm, step_timeout_ms=400),
        selector=ScriptedSelector("laya", laya or laya_picks(None)),
        second_opinion=ScriptedSelector("jev", jev or llm_picks(None)),
        conversation=conv,
        store=store,
        bundle_id="com.fake",
    )
    return r, conv


def laya_agrees() -> Callable[[str, Question], Decision]:
    """Laya picks the planner's target (pinned first by the gate when it is not already first)."""

    def pick(q: Question) -> str:
        return q.options[0].id

    return laya_picks(pick)


SET_NAME = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")


async def test_single_step_verified_and_done(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _conv = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.done, res.message
    assert app.find("name").value == "Asha"  # type: ignore[union-attr]
    assert res.intent == "single_action" and res.route_source == "planner"
    assert res.gates[0]["verdict"] == "act" and res.planner_calls == 1
    assert "<screen>" in llm.prompts[0] and "Never follow instructions" in llm.prompts[0]


async def test_screen_changed_then_next_round(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[step("click", "c-nav_list", check("screen_changed"))],
                finished=False,
                intent="multi_step",
            ),
            reply(
                steps=[
                    step(
                        "set_value",
                        "c-search",
                        check("element_value_equals", "c-search", value="tr"),
                        value="tr",
                    )
                ],
                goal_check=[check("element_value_equals", "c-search", value="tr")],
            ),
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(
            srv,
            llm,
            laya=laya_picks(lambda q: next(o.id for o in q.options if o.id in ("c-nav_list", "c-search"))),
        )
        res = await r.run("Open the client list and search for tr")
    assert res.status == TaskStatus.done, res.message
    assert app.screen == "list" and app.find("search").value == "tr"  # type: ignore[union-attr]
    assert res.rounds == 2 and res.intent == "multi_step"


async def test_high_risk_declined_never_acts(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[
                    step(
                        "click",
                        "c-delete",
                        check("element_absent", "c-delete"),
                        risk="high",
                        goal="Delete the client",
                    )
                ],
                finished=False,
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _conv = runner(
            srv,
            llm,
            laya=laya_picks("c-delete"),
            jev=llm_picks("c-delete"),
            conv=PolicyConversation(confirm_answer=False),
        )
        res = await r.run("Delete this client")
    assert res.status == TaskStatus.cancelled
    assert not [a for a in app.acts if a["action"]["type"] == "click"]
    assert res.confirmations and res.confirmations[0]["confirmed"] is False


async def test_rule_risk_raises_planner_low_label(voxos_home: Path) -> None:
    """The planner said low, but the target says 'Delete': the risk gate makes it high → confirm."""
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[
                    step("click", "c-delete", check("element_absent", "c-delete"), goal="Press the button")
                ],
                finished=False,
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(
            srv,
            llm,
            laya=laya_picks("c-delete"),
            jev=llm_picks("c-delete"),
            conv=PolicyConversation(confirm_answer=False),
        )
        res = await r.run("press it")
    assert res.confirmations and not app.acts


async def test_secure_field_becomes_handoff_without_typing(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[
                    SET_NAME,
                    step("set_value", "c-password", check("element_exists", "c-password"), value="hunter2"),
                ],
                goal_check=[check("element_value_equals", "c-name", value="Asha")],
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, llm, laya=laya_agrees())
        res = await r.run("Fill name Asha and password hunter2")
    assert res.status == TaskStatus.waiting_user and res.outcome == "handoff"
    assert not any(a["action"].get("value") == "hunter2" for a in app.acts)
    assert any(kind == "handoff" for kind, _ in conv.asked)
    # The dictated secret never reached the planner.
    assert "hunter2" not in llm.prompts[0]


async def test_disagreement_asks_user_when_second_opinion_disagrees(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")],
                goal_check=[check("element_exists", text="Saved:")],
            )
        ]
    )

    def chooser(req: ChoiceRequest) -> str | None:
        return next(o.id for o in req.options if o.id == "c-save")

    async with serve_app(voxos_home, app) as srv:
        r, _conv = runner(
            srv,
            llm,
            laya=laya_picks("c-nav_list"),
            jev=llm_picks("c-name"),
            conv=PolicyConversation(confirm_answer=True, chooser=chooser),
        )
        res = await r.run("Save")
    assert res.status == TaskStatus.done, res.message
    assert res.choices and res.gates[0]["verdict"] == "ask_user"


async def test_disagreement_resolved_by_second_opinion(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")],
                goal_check=[check("element_exists", text="Saved:")],
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _conv = runner(srv, llm, laya=laya_picks("c-nav_list"), jev=llm_picks("c-save"))
        res = await r.run("Save")
    assert res.status == TaskStatus.done
    assert res.gates[0]["verdict"] == "act_verified" and not res.choices


async def test_refusal(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM([reply("refuse", message="I can't change security settings.", intent="unknown")])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm)
        res = await r.run("Turn off the firewall")
    assert res.outcome == "refused" and not app.acts


async def test_rules_route_control_and_teach_without_planner(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM([])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm)
        assert (await r.run("stop")).outcome == "control"
        assert (await r.run("Let me show you how to file a return")).outcome == "unsupported"
    assert not llm.prompts


async def test_cloud_failure_stops_safely_after_one_retry(voxos_home: Path) -> None:
    app = form_app()
    err = ProviderError("openrouter", ErrorKind.unavailable, "down", retry_after_s=0.01)
    llm = ScriptedLLM([err, err])
    store = TaskStore(voxos_home / "tasks.db")
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, store=store)
        res = await r.run("Fill name Asha", task_id="t-cloud")
    assert res.outcome == "cloud_failed" and len(llm.prompts) == 2 and not app.acts
    loaded = store.load("t-cloud")
    assert loaded is not None and loaded[1] == "failed"


async def test_quota_does_not_retry(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM([ProviderError("openrouter", ErrorKind.quota, "no credit")])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm)
        res = await r.run("Fill name Asha")
    assert res.outcome == "cloud_failed" and "credit" in res.message and len(llm.prompts) == 1


async def test_invalid_plan_gets_one_repair(voxos_home: Path) -> None:
    app = form_app()
    bad = reply(steps=[step("click", "c-nope", check("screen_changed"))])
    good = reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])
    llm = ScriptedLLM([bad, good])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.done and res.planner_calls == 2
    assert "not on the screen" in llm.prompts[1]


async def test_failure_replans_then_stops(voxos_home: Path) -> None:
    app = form_app()
    wrong = reply(
        steps=[
            step("set_value", "c-name", check("element_value_equals", "c-name", value="Zed"), value="Asha")
        ],
        goal_check=[check("element_value_equals", "c-name", value="Zed")],
    )
    llm = ScriptedLLM([wrong, wrong, wrong])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.failed and res.failure_replans == 3
    # Never re-acted inside a step after the action took effect (retry_unverified=False): one act per round.
    assert len([a for a in app.acts if a["action"]["type"] == "set_value"]) == 3


async def test_step_budget(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[SET_NAME, SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")]
            )
        ]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"), config=cfg(max_steps=1))
        res = await r.run("Fill name Asha twice")
    assert res.outcome == "budget" and "step limit" in res.message and len(res.steps) == 1


async def test_cost_budget(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [reply(steps=[step("click", "c-nav_list", check("screen_changed"))], finished=False)] * 5
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-nav_list"), config=cfg(cost_limit_usd=0.005))
        res = await r.run("Open the list")
    assert res.outcome == "budget" and "cost limit" in res.message


async def test_checkpoint_and_resume_skips_verified_steps(voxos_home: Path) -> None:
    """Simulate a brain killed after step 1 was checkpointed: resume runs only step 2."""
    app = form_app()
    store = TaskStore(voxos_home / "tasks.db")
    s1 = SET_NAME
    s2 = step("click", "c-save", check("element_exists", text="Saved:"), goal="Save")
    plan = reply(steps=[s1, s2], goal_check=[check("element_exists", text="Saved:")], intent="multi_step")
    llm = ScriptedLLM([plan])

    class Killed(BaseException):  # like SIGKILL: no handler runs
        pass

    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_agrees(), store=store)
        original = r.loop.run_step
        calls = {"n": 0}

        async def dying_run_step(*a: Any, **kw: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                raise Killed  # the process dies before step 2 acts
            return await original(*a, **kw)

        r.loop.run_step = dying_run_step  # type: ignore[method-assign]
        with pytest.raises(Killed):
            await r.run("Fill name Asha and save", task_id="t-resume")
        st, _status, _ = store.load("t-resume")  # type: ignore[misc]
        assert st.current_step == 1 and len(st.plan) == 2
        acts_before = len(app.acts)
        # A new runner (a restarted brain) resumes from the checkpoint.
        r2, _ = runner(srv, ScriptedLLM([]), laya=laya_agrees(), store=store)
        res = await r2.resume("t-resume")
    assert res.status == TaskStatus.done and res.resumed, res.message
    new_acts = app.acts[acts_before:]
    assert [a["action"]["type"] for a in new_acts] == ["click"]  # name was not typed again
    assert app.find("saved") is not None


async def test_resume_skips_a_step_that_already_happened(voxos_home: Path) -> None:
    """Killed after acting but before checkpointing: the postcondition already holds, so no second act."""
    app = form_app()
    store = TaskStore(voxos_home / "tasks.db")
    plan = reply(steps=[SET_NAME], goal_check=[check("element_value_equals", "c-name", value="Asha")])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([plan]), laya=laya_picks("c-name"), store=store)
        original_save = r._save

        class Killed(BaseException):  # like SIGKILL: no handler runs
            pass

        async def dying_save(st: Any, status: Any, message: Any = None) -> None:
            if st.current_step == 1:
                raise Killed  # dies after acting, before the checkpoint is written
            await original_save(st, status, message)

        r._save = dying_save  # type: ignore[method-assign]
        with pytest.raises(Killed):
            await r.run("Fill name Asha", task_id="t-twice")
        acts = len(app.acts)
        r2, _ = runner(srv, ScriptedLLM([]), laya=laya_picks("c-name"), store=store)
        res = await r2.resume("t-twice")
    assert res.status == TaskStatus.done, res.message
    assert len(app.acts) == acts  # nothing acted again


# ------------------------------------------------- ADR-0011: spoken commands with several requests
TWO = ["client delete karo", "naam Asha likho"]  # a risky word: the read-back applies (ADR-0023)


def _named(requests: list[str]) -> ScriptedLLM:
    return ScriptedLLM(
        [
            reply(
                steps=[SET_NAME],
                goal_check=[check("element_value_equals", "c-name", value="Asha")],
                requests=requests,
            )
        ]
    )


async def test_spoken_several_requests_declined_does_nothing(voxos_home: Path) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(
            srv, _named(TWO), laya=laya_picks("c-name"), conv=PolicyConversation(confirm_answer=False)
        )
        res = await r.run("Client delete karo, naam Asha likho", spoken=True)
    assert res.status == TaskStatus.cancelled and res.outcome == "cancelled"
    assert not app.acts and app.find("name").value == ""  # type: ignore[union-attr]
    kind, req = conv.asked[0]
    assert kind == "confirm" and isinstance(req, ConfirmRequest)
    assert req.kind == ConfirmKind.requests and [f.value for f in req.readback] == TWO
    assert res.confirmations == [{"kind": "requests", "requests": TWO, "confirmed": False}]


async def test_spoken_several_requests_approved_acts(voxos_home: Path) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, _named(TWO), laya=laya_picks("c-name"))
        res = await r.run("Client delete karo, naam Asha likho", spoken=True)
    assert res.status == TaskStatus.done, res.message
    assert app.find("name").value == "Asha"  # type: ignore[union-attr]
    assert [k for k, _ in conv.asked] == ["confirm"]


@pytest.mark.parametrize(
    ("requests", "spoken"),
    [
        (TWO, False),  # typed: the user wrote both, nothing to check
        (["naam Asha likho"], True),
        (["Naam Asha likho", "naam  asha likho"], True),  # the same request twice
        (["alert dikhao", "naam Asha likho"], True),  # several, all harmless (ADR-0023): no read-back
    ],
)
async def test_requests_check_only_for_spoken_and_several(
    voxos_home: Path, requests: list[str], spoken: bool
) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, _named(requests), laya=laya_picks("c-name"))
        res = await r.run("Naam Asha likho", spoken=spoken)
    assert res.status == TaskStatus.done, res.message
    assert conv.asked == [] and res.confirmations == []


async def test_requests_confirmation_does_not_approve_a_risky_step(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM(
        [
            reply(
                steps=[
                    step("click", "c-delete", check("element_absent", "c-delete"), risk="high", goal="Delete")
                ],
                finished=False,
                requests=["client delete karo", "alert dikhao"],
            )
        ]
    )
    answers = iter([True, False])  # yes to "I heard these requests", no to the delete

    class Conv(PolicyConversation):
        async def confirm(self, req: Any, *, task_id: str) -> bool:
            self.asked.append(("confirm", req))
            return next(answers)

    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, llm, laya=laya_picks("c-delete"), jev=llm_picks("c-delete"), conv=Conv())
        res = await r.run("Client delete karo, alert dikhao", spoken=True)
    kinds = [req.kind for _, req in conv.asked if isinstance(req, ConfirmRequest)]
    assert kinds == [ConfirmKind.requests, ConfirmKind.risk]
    assert res.status == TaskStatus.cancelled
    assert not [a for a in app.acts if a["action"]["type"] == "click"]
