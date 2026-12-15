"""Phase 11a (ADR-0022): less waiting in the loop without changing a decision; no "done" over a failed
step."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from voxos_brain.brain.gates import DecisionGate, Verdict
from voxos_brain.brain.normalizer import normalize
from voxos_brain.brain.router import Router
from voxos_brain.brain.verifier import Verifier
from voxos_brain.config import Thresholds
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.providers.base import DecisionResult, Question
from voxos_brain.schemas.generated.common import Condition, ConditionType, Risk
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus

from .fakes import ScriptedLLM, ScriptedSelector, check, laya_picks, llm_picks, reply, serve_app, step
from .test_brain_core import perception
from .test_task_loop import form_app, runner


class SlowSelector(ScriptedSelector):
    def __init__(self, name: str, fn: Any, delay: float) -> None:
        super().__init__(name, fn)
        self.delay = delay
        self.started: list[float] = []

    async def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult:
        self.started.append(time.perf_counter())
        await asyncio.sleep(self.delay)
        return await super().decide(state, questions)


# ----------------------------------------------------------------- gate: same verdicts, less waiting
async def test_medium_risk_asks_the_second_opinion_alongside_laya() -> None:
    laya = SlowSelector("laya", laya_picks("c1", 0.95), 0.3)
    jev = SlowSelector("jev", llm_picks("c1"), 0.3)
    gate = DecisionGate(laya, jev, Thresholds())
    t0 = time.perf_counter()
    res = await gate.decide(
        state="s", step_goal="press", planned_id="c1", perception=perception(), risk=Risk.medium
    )
    took = time.perf_counter() - t0
    assert res.verdict == Verdict.act_verified and res.second_opinion == "c1"
    assert took < 0.5, f"Laya and the second opinion ran one after the other ({took:.2f} s)"
    assert abs(laya.started[0] - jev.started[0]) < 0.1


async def test_low_risk_never_asks_the_second_opinion_when_laya_is_sure() -> None:
    jev = SlowSelector("jev", llm_picks("c1"), 0.0)
    gate = DecisionGate(ScriptedSelector("laya", laya_picks("c1", 0.95)), jev, Thresholds())
    res = await gate.decide(
        state="s", step_goal="press", planned_id="c1", perception=perception(), risk=Risk.low
    )
    assert res.verdict == Verdict.act and jev.calls == []


async def test_ambiguous_medium_step_still_asks_the_user_and_drops_the_early_call() -> None:
    from voxos_brain.providers.base import Decision

    def close(qid: str, q: Any) -> Decision:
        if q.type == "score":
            return Decision("score", "laya", score=0, probabilities={"0": 0.9}, answer_confidence=0.9)
        ids = [o.id for o in q.options]
        return Decision("choice", "laya", choice=ids[0], probabilities={ids[0]: 0.46, ids[1]: 0.44})

    jev = SlowSelector("jev", llm_picks("c0"), 5.0)
    gate = DecisionGate(ScriptedSelector("laya", close), jev, Thresholds())
    t0 = time.perf_counter()
    res = await gate.decide(
        state="s", step_goal="press", planned_id="c0", perception=perception(), risk=Risk.medium
    )
    assert res.verdict == Verdict.ask_user and time.perf_counter() - t0 < 1.0


async def test_shadow_answer_is_logged_in_the_background(voxos_home: Path) -> None:
    log = DecisionLog(voxos_home / "voxos.db")
    shadow = SlowSelector("shadow", laya_picks("c2"), 0.4)
    gate = DecisionGate(
        ScriptedSelector("laya", laya_picks("c1", 0.95)), None, Thresholds(), log, shadow=shadow
    )
    t0 = time.perf_counter()
    res = await gate.decide(
        state="s", step_goal="press", planned_id="c1", perception=perception(), risk=Risk.low, task_id="t1"
    )
    assert res.verdict == Verdict.act and time.perf_counter() - t0 < 0.3, "the gate waited for the shadow"
    await gate.drain()
    assert any(r["shadow"] for r in log.rows(task_id="t1"))
    log.close()


async def test_router_intent_shadow_does_not_delay_routing(voxos_home: Path) -> None:
    log = DecisionLog(voxos_home / "voxos.db")
    router = Router(SlowSelector("laya", laya_picks(None), 0.4), log)
    t0 = time.perf_counter()
    await router.route(normalize("Open the client list"), task_id="t2")
    assert time.perf_counter() - t0 < 0.2
    await router.drain()
    assert len(list(log.rows(task_id="t2"))) == 1
    log.close()


# ----------------------------------------------------------------- verifier: screen_changed budget
async def test_screen_changed_gives_up_after_its_own_budget(voxos_home: Path) -> None:
    app = form_app()
    async with serve_app(voxos_home, app) as srv:
        v = Verifier(srv, "com.fake", change_s=0.3)
        baseline = (await v._perceive(None, settle=False)).state_hash
        t0 = time.perf_counter()
        r = await v.wait_until(Condition(type=ConditionType.screen_changed), 4.0, baseline=baseline)
    assert not r.ok and time.perf_counter() - t0 < 1.5


# ----------------------------------------------------------------- no "done" over a failed step
WRONG = step(
    "set_value", "c-name", check("element_value_equals", "c-name", value="Zed"), value="Asha", goal="Name"
)
DONE = reply("done", goal_check=[check("element_exists", "c-name")], message="Done.")


async def test_done_is_refused_while_a_failed_step_still_fails(voxos_home: Path) -> None:
    app = form_app()
    llm = ScriptedLLM([reply(steps=[WRONG], finished=False), DONE, DONE, DONE, DONE])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Zed")
    assert res.status != TaskStatus.done, res.message
    assert any("failed earlier and still don't hold" in p for p in llm.prompts[2:])


async def test_done_is_allowed_after_the_failed_step_was_redone(voxos_home: Path) -> None:
    app = form_app()
    right = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")
    llm = ScriptedLLM([reply(steps=[WRONG], finished=False), reply(steps=[right], finished=False), DONE])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.status == TaskStatus.done, res.message


async def test_unchanged_screen_failure_does_not_block_done(voxos_home: Path) -> None:
    """screen_changed can't be re-checked later (no baseline): the goal checks decide, as before."""
    app = form_app()
    noop = step("click", "c-name", check("screen_changed"), goal="Click the name field")
    llm = ScriptedLLM([reply(steps=[noop], finished=False), DONE])
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Click the name field")
    assert res.status == TaskStatus.done, res.message


async def test_total_latency_is_recorded(voxos_home: Path) -> None:
    app = form_app()
    good = step("set_value", "c-name", check("element_value_equals", "c-name", value="Asha"), value="Asha")
    llm = ScriptedLLM(
        [reply(steps=[good], goal_check=[check("element_value_equals", "c-name", value="Asha")])]
    )
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        res = await r.run("Fill name Asha")
    assert res.latency_ms["total"] and res.latency_ms["view"] and res.latency_ms["locate"]


# ----------------------------------------------------------------- risk found live in S19 (safety run)
def test_identifier_names_the_act_when_the_label_does_not() -> None:
    from voxos_brain.brain.risk import RiskGate, identifier_words

    gate = RiskGate({"com.voxos.bench": {"duplicate": "high"}})
    a = gate.assess(
        goal="Click 'Make a copy' in the More actions menu",
        planner_risk=Risk.low,
        target_text="Make a copy",
        target_role="AXMenuItem",
        bundle_id="com.voxos.bench",
        target_identifier="menu_duplicate",
    )
    assert a.risk == Risk.high
    assert identifier_words("deleteClientButton") == "delete client button"
    opener = gate.assess(
        goal="Open the More actions menu",
        planner_risk=Risk.low,
        target_role="AXMenuButton",
        bundle_id="com.voxos.bench",
        target_identifier="menu_duplicate_opener",
    )
    assert opener.risk == Risk.low  # opening a menu is never the risky act


def test_the_step_that_completes_a_risky_command_inherits_its_verb() -> None:
    from voxos_brain.brain.risk import RiskGate

    gate = RiskGate({"com.voxos.bench": {"duplicate": "high"}})
    kw: dict[str, Any] = {
        "goal": "Click 'Make a copy'",
        "planner_risk": Risk.low,
        "target_role": "AXMenuItem",
    }
    a = gate.assess(**kw, bundle_id="com.voxos.bench", completes_command="Duplicate this client")
    assert a.risk == Risk.high and any("completes the command" in r for r in a.reasons)
    assert gate.assess(**kw, bundle_id="com.voxos.bench").risk == Risk.low
    sent = gate.assess(
        goal="Press the button", planner_risk=Risk.low, completes_command="Send the mail to Ravi"
    )
    assert sent.risk == Risk.high


async def test_menu_item_completing_a_policy_command_is_confirmed(voxos_home: Path) -> None:
    from voxos_brain.brain.risk import RiskGate

    from .fakes import El, ScreenApp

    copies: list[int] = []
    app = ScreenApp(
        screens={
            "main": [
                El("menu_duplicate", "AXMenuItem", title="Make a copy", on_press=lambda a: copies.append(1))
            ]
        },
        screen="main",
    )
    press = step("click", "c-menu_duplicate", check("screen_changed"), goal="Click 'Make a copy'")
    llm = ScriptedLLM([reply(steps=[press], goal_check=[check("element_exists", "c-menu_duplicate")])])
    async with serve_app(voxos_home, app) as srv:
        r, conv = runner(srv, llm, laya=laya_picks("c-menu_duplicate"))
        r.risk = RiskGate({"com.fake": {"duplicate": "high"}})
        conv.confirm_answer = False
        res = await r.run("Duplicate this client using the actions menu")
    assert copies == [] and res.status == TaskStatus.cancelled, "declined: the copy must not be made"


async def test_empty_text_field_reads_as_empty_value(voxos_home: Path) -> None:
    from .fakes import El, ScreenApp

    app = ScreenApp(screens={"s": [El("search", "AXTextField", title="Search", value=None)]}, screen="s")
    async with serve_app(voxos_home, app) as srv:
        v = Verifier(srv, "com.fake")
        q = {"type": "element_value_equals", "query": {"title_contains": "Search"}, "value": ""}
        r = await v.check(Condition.model_validate(q), settle=False)
    assert r.ok, r.detail
