"""Normalizer, risk gate, router, plan validation and the §5.4 decision gate (no IPC, no cloud)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.gates import DecisionGate, Verdict
from voxos_brain.brain.normalizer import SECRET_MASK, normalize, transliterate
from voxos_brain.brain.planner import PlanReply, ScreenView, fingerprint_of, to_plan
from voxos_brain.brain.risk import RiskGate
from voxos_brain.brain.router import Intent, Router
from voxos_brain.config import Thresholds
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.memory.tasks import TaskStore
from voxos_brain.schemas import TaskState
from voxos_brain.schemas.generated.common import ActionType, ConditionType, Risk
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult
from voxos_brain.schemas.generated.task_state import Budget

from .fakes import ScriptedSelector, check, laya_picks, llm_picks, reply, step

NOW = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.UTC)


# ----------------------------------------------------------------- normalizer
@pytest.mark.parametrize(
    "text",
    [
        "Password hunter2 daal do",
        "my password is Sup3r$ecret",
        "OTP 482913 daalo",
        "PIN: 4321",
        "पासवर्ड abc123 डालो",
    ],
)
def test_secrets_are_masked(text: str) -> None:
    n = normalize(text, now=NOW)
    assert n.secret_masked and SECRET_MASK in n.original
    for secret in ("hunter2", "Sup3r$ecret", "482913", "4321", "abc123"):
        assert secret not in n.original and secret not in n.text and secret not in n.for_planner()


@pytest.mark.parametrize("text", ["Click the password box and type the password", "Open the password field"])
def test_secret_keywords_without_a_secret(text: str) -> None:
    n = normalize(text, now=NOW)
    assert not n.secret_masked and n.original == text


def test_numbers_dates_language() -> None:
    assert normalize("Set volume to eighty", now=NOW).text == "Set volume to 80"
    assert normalize("Count ko paanch karo", now=NOW).text == "Count ko 5 karo"
    assert normalize("Naam Ramesh Das daalo", now=NOW).text == "Naam Ramesh Das daalo"  # not "10"
    assert normalize("Fill this one", now=NOW).text == "Fill this one"
    assert normalize("daal do", now=NOW).text == "daal do"  # Hindi "do" is the verb
    n = normalize("is mahine ki filings dikhao", now=NOW)
    assert n.language == "mixed" and n.dates[0].resolved.startswith("2026-12")
    assert normalize("pichle mahine", now=NOW).dates[0].resolved.startswith("2026-11")
    assert normalize("Open the client list", now=NOW).language == "en-IN"
    h = normalize("क्लाइंट में मुंबई खोजो", now=NOW)
    assert h.language == "hi-IN" and h.romanized and "khojo" in h.romanized
    assert "मुंबई" in h.for_planner()  # literal values stay in the original script
    assert transliterate("नाम") == "naam"


# ----------------------------------------------------------------- risk
def test_risk_rules() -> None:
    g = RiskGate()
    assert g.rule_risk(goal="Send the message").risk == Risk.high
    assert g.rule_risk(goal="Click", target_text="Submit form (Button)").risk == Risk.high
    assert g.rule_risk(goal="Message bhej do").risk == Risk.high
    assert g.rule_risk(goal="Sort filings by amount").risk == Risk.low  # "file" ≠ "filings"
    assert (
        g.rule_risk(goal="Open the menu", target_text="Delete", target_role="AXMenuButton").risk == Risk.low
    )
    assert g.rule_risk(goal="Reply", bundle_id="com.apple.mail").risk == Risk.medium
    a = g.assess(goal="Set name", planner_risk=Risk.low, model_risk=Risk.medium)
    assert a.risk == Risk.medium and not a.needs_confirmation
    assert g.assess(goal="Set name", planner_risk=Risk.high).needs_confirmation  # never lowered


def test_app_policy_file(tmp_path: Path) -> None:
    (tmp_path / "app_policy.toml").write_text('["com.acme.app"]\narchive = "high"\n')
    g = RiskGate.load(tmp_path)
    assert g.rule_risk(goal="Archive it", bundle_id="com.acme.app").risk == Risk.high
    (tmp_path / "app_policy.toml").write_text('["com.acme.app"]\narchive = "extreme"\n')
    with pytest.raises(ValueError):
        RiskGate.load(tmp_path)


# ----------------------------------------------------------------- router
async def test_router_rules_and_shadow(voxos_home: Path) -> None:
    log = DecisionLog(voxos_home / "voxos.db")
    sel = ScriptedSelector("laya", laya_picks("unknown"))
    r = Router(sel, log)
    assert (await r.route(normalize("ruko", now=NOW))).intent == Intent.control
    assert (await r.route(normalize("open example.com", now=NOW))).intent == Intent.open_url
    assert (await r.route(normalize("Do this for every row in the sheet", now=NOW))).intent == Intent.batch
    from_file = await r.route(normalize("Add these clients from this Excel file", now=NOW))
    assert from_file.intent == Intent.batch
    for app_cmd in (
        "new Excel sheet",
        "excel mein nayi sheet banao",
        "excel mein nayi sheet banao aur likho budget",
        "open a new spreadsheet in Excel",
        "open Excel",
        "excel kholo",
    ):
        assert (await r.route(normalize(app_cmd, now=NOW))).intent != Intent.batch, app_cmd
    for batch_cmd in (  # S23b gate review: these must stay batches (refused), not reach the planner
        "Excel se clients add karo",
        "add all clients from Excel",
        "use this Excel sheet to fill the form",
        "Excel sheet ke saare clients add karo",
        "fill the form for each name in Excel",
        "import my spreadsheet into the app",
        "run the skill on clients.xlsx",
        "open the Excel file and add every row",
    ):
        assert (await r.route(normalize(batch_cmd, now=NOW))).intent == Intent.batch, batch_cmd
    assert (await r.route(normalize("Let me show you how", now=NOW))).intent == Intent.teach
    deferred = await r.route(normalize("Set category to Company", now=NOW))
    assert deferred.deferred  # Laya said "unknown" but is never acted on (ADR-0008)
    await r.drain()  # logged in the background (ADR-0022)
    rows = list(log.rows())
    assert len(rows) == 20 and all(row["shadow"] == 1 for row in rows)
    log.close()


# ----------------------------------------------------------------- plan validation
def view(*cands: dict[str, Any], focused: str | None = None) -> ScreenView:
    base = {"enabled": True, "focused": False, "frame": {"x": 0, "y": 0, "w": 1, "h": 1}, "source": "ax"}
    return ScreenView.of(
        PerceiveResult.model_validate(
            {
                "app": {"bundle_id": "com.x", "name": "X"},
                "timestamp": 1,
                "state_hash": "h",
                "candidates": [{**base, **c} for c in cands],
                "secure_fields_present": False,
                **({"focused_candidate_id": focused} if focused else {}),
            }
        )
    )


V = view(
    {"id": "c1", "role": "AXTextField", "identifier": "name", "title": "Name", "value": ""},
    {
        "id": "c2",
        "role": "AXTextField",
        "subrole": "AXSecureTextField",
        "title": "Password",
        "value_redacted": True,
    },
    {"id": "c3", "role": "AXButton", "title": "Save", "path_fingerprint": "/w/b"},
    {"id": "c4", "role": "AXButton", "title": "Off", "enabled": False},
)


def plan_of(r: dict[str, Any]) -> Any:
    return to_plan(PlanReply.model_validate(r), V, "com.x")


def test_valid_plan_converts_to_steps() -> None:
    p = plan_of(
        reply(
            steps=[step("set_value", "c1", check("element_value_equals", "c1", value="A"), value="A")],
            goal_check=[check("element_value_equals", "c1", value="A")],
        )
    )
    assert p.valid and len(p.steps) == 1
    s = p.steps[0]
    assert s.action.type == ActionType.set_value and s.action.target.fingerprint.identifier == "name"
    assert s.postcondition.query.fingerprint.identifier == "name"
    assert s.on_fail.value == "replan"


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (reply(steps=[step("click", "c9", check("screen_changed"))], finished=False), "not on the screen"),
        (reply(steps=[step("click", "c4", check("screen_changed"))], finished=False), "disabled"),
        (reply(steps=[step("click", None, check("screen_changed"))], finished=False), "needs a target"),
        (
            reply(steps=[step("click", "c3", check("screen_changed"), risk="medium")], finished=False),
            "low-risk",
        ),
        (reply(steps=[step("click", "c3", check("screen_changed"))]), "goal_check"),
        (reply("done", goal_check=[check("screen_changed")]), "cannot prove"),
        (reply(steps=[step("set_value", "c1", check("element_exists"))], finished=False), "needs value"),
        (reply(steps=[step("key_combo", None, check("screen_changed"))], finished=False), "needs keys"),
        (reply("ask_user"), "question"),
        (reply("act", finished=False), "needs steps"),
    ],
)
def test_invalid_plans(bad: dict[str, Any], error: str) -> None:
    p = plan_of(bad)
    assert not p.valid and any(error in e for e in p.errors), p.errors


def test_secure_target_becomes_handoff() -> None:
    p = plan_of(
        reply(
            steps=[
                step("set_value", "c1", check("element_value_equals", "c1", value="A"), value="A"),
                step("set_value", "c2", check("element_exists", "c2"), value="x"),
            ],
            goal_check=[check("element_value_equals", "c1", value="A")],
        )
    )
    assert p.valid and len(p.steps) == 1 and p.handoff_reason


def test_fingerprint_without_identifier_keeps_text_and_path() -> None:
    fp = fingerprint_of(V.by_id["c3"].model_copy())
    assert fp.identifier is None and fp.title == "Save" and fp.path == "/w/b" and fp.role == "AXButton"


def test_untargeted_keys_get_the_task_app() -> None:
    p = plan_of(
        reply(steps=[step("key_combo", None, check("screen_changed"), keys=["Cmd", "R"])], finished=False)
    )
    assert p.steps[0].action.bundle_id == "com.x" and p.steps[0].action.keys == ["cmd", "r"]


def test_screen_render_hides_secrets() -> None:
    text = V.render()
    assert "<secret>" in text and "secure" in text and "c2 |" in text


# ----------------------------------------------------------------- decision gate
def perception(n: int = 4) -> PerceiveResult:
    base = {"enabled": True, "focused": False, "frame": {"x": 0, "y": 0, "w": 1, "h": 1}, "source": "ax"}
    return PerceiveResult.model_validate(
        {
            "app": {"bundle_id": "com.x", "name": "X"},
            "timestamp": 1,
            "state_hash": "h",
            "candidates": [{**base, "id": f"c{i}", "role": "AXButton", "title": f"B{i}"} for i in range(n)]
            + [{**base, "id": "cx", "role": "AXButton"}],  # no text: never offered to Laya
            "secure_fields_present": False,
        }
    )


async def decide(laya: Any, jev: Any, risk: Risk = Risk.low, planned: str = "c1") -> Any:
    gate = DecisionGate(
        ScriptedSelector("laya", laya) if laya else None,
        ScriptedSelector("jev", jev) if jev else None,
        Thresholds(),
    )
    return await gate.decide(
        state="s", step_goal="press", planned_id=planned, perception=perception(), risk=risk
    )


async def test_gate_matrix() -> None:
    assert (await decide(laya_picks("c1", 0.95), None)).verdict == Verdict.act
    assert (await decide(laya_picks("c1", 0.80), None)).verdict == Verdict.act_verified
    assert (await decide(laya_picks("c1", 0.95), None, Risk.medium)).verdict == Verdict.ask_user  # needs 2nd
    assert (
        await decide(laya_picks("c1", 0.95), llm_picks("c1"), Risk.medium)
    ).verdict == Verdict.act_verified
    assert (await decide(laya_picks("c1", 0.5), llm_picks("c1"))).verdict == Verdict.act_verified
    assert (await decide(laya_picks("c2", 0.99), llm_picks("c1"))).verdict == Verdict.act_verified
    assert (await decide(laya_picks("c2", 0.99), llm_picks("c2"))).verdict == Verdict.ask_user
    assert (await decide(None, llm_picks("c1"))).verdict == Verdict.act_verified  # selector missing
    assert (await decide(None, None)).verdict == Verdict.ask_user


async def test_gate_never_offers_unnamed_elements() -> None:
    laya = ScriptedSelector("laya", laya_picks("c1"))
    gate = DecisionGate(laya, None, Thresholds())
    await gate.decide(state="s", step_goal="press", planned_id="c1", perception=perception(), risk=Risk.low)
    assert "cx" not in {o.id for o in laya.calls[0]["target"].options}


async def test_gate_ambiguity_on_medium_risk_asks() -> None:
    def close(qid: str, q: Any) -> Any:
        from voxos_brain.providers.base import Decision

        if q.type == "score":
            return Decision("score", "laya", score=0, probabilities={"0": 1.0, "1": 0.0, "2": 0.0})
        probs = {o.id: 0.0 for o in q.options} | {"c1": 0.48, "c2": 0.46}
        return Decision("choice", "laya", choice="c1", probabilities=probs, answer_confidence=0.48)

    r = await decide(close, llm_picks("c1"), Risk.medium)
    assert r.verdict == Verdict.ask_user and "within" in r.reasons[0]


# ----------------------------------------------------------------- task store
def test_task_store_roundtrip(voxos_home: Path) -> None:
    store = TaskStore(voxos_home / "tasks.db")
    st = TaskState(task_id="t1", goal="g", plan=[], current_step=0, budget=Budget(), mode="hybrid")
    store.save(st, "running")
    assert [t[0] for t in store.active()] == ["t1"]
    store.save(st, "done", "ok")
    assert list(store.active()) == []
    loaded = store.load("t1")
    assert loaded is not None and loaded[1] == "done" and loaded[2] == "ok"
    assert oct((voxos_home / "tasks.db").stat().st_mode & 0o777) == "0o600"
    store.close()


def test_condition_type_has_screen_changed() -> None:
    assert ConditionType.screen_changed.value == "screen_changed"


# ----------------------------------------------------------------- PII vault (ADR-0008)
def test_vault_roundtrip_and_never_restore() -> None:
    from voxos_brain.trust.redaction import Vault

    v = Vault()
    text = v.redact(
        "mail neha@gupta.example and neha@gupta.example, card 4111 1111 1111 1111, call 9876543210"
    )
    assert "neha@" not in text and "4111" not in text and "9876543210" not in text
    assert text.count("[[EMAIL_1]]") == 2 and "[[CARD_1]]" in text
    assert v.restore("[[EMAIL_1]]") == "neha@gupta.example"
    assert v.restore("[[CARD_1]]") == "[[CARD_1]]" and Vault.blocked("x [[CARD_1]]")
    assert v.restore("[[PHONE_1]]") == "9876543210"


async def test_planner_restores_placeholders_and_refuses_cards() -> None:
    from voxos_brain.brain.planner import PlanContext, Planner

    def echo_email(prompt: str) -> dict[str, Any]:
        assert "a@b.example" not in prompt and "[[EMAIL_1]]" in prompt
        return reply(
            steps=[
                step(
                    "set_value",
                    "c1",
                    check("element_value_equals", "c1", value="[[EMAIL_1]]"),
                    value="[[EMAIL_1]]",
                )
            ],
            goal_check=[check("element_value_equals", "c1", value="[[EMAIL_1]]")],
        )

    from .fakes import ScriptedLLM

    ctx = PlanContext(command="Command: email a@b.example daalo", intent="x", app_bundle_id="com.x")
    plan = await Planner(ScriptedLLM([echo_email])).plan(ctx, V)
    assert plan.valid and plan.steps[0].action.value == "a@b.example"
    assert plan.steps[0].postcondition.value == "a@b.example"
    card = reply(steps=[step("set_value", "c1", check("element_exists", "c1"), value="[[CARD_1]]")])
    ctx2 = PlanContext(command="Command: card 4111 1111 1111 1111 daalo", intent="x", app_bundle_id="com.x")
    refused = await Planner(ScriptedLLM([card])).plan(ctx2, V)
    assert refused.reply.status == "refuse" and not refused.steps


def test_focusing_a_secure_field_ends_the_plan_with_a_handoff() -> None:
    p = plan_of(
        reply(
            steps=[
                step("focus", "c2", check("focused_element_is", "c2")),
                step("click", "c3", check("element_exists", text="Saved")),
            ],
            goal_check=[check("element_exists", text="Saved")],
        )
    )
    assert p.valid and len(p.steps) == 1 and p.handoff_reason
