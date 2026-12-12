"""Skill compiler (PRD §7.2 step 3, ADR-0016): recording → step contracts, parameters, postconditions."""

from __future__ import annotations

from typing import Any

import pytest

from voxos_brain.schemas.generated.common import ActionType, ConditionType, Risk
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent
from voxos_brain.schemas.generated.skill import SkillParamType
from voxos_brain.skills.binding import BindError, bind_steps
from voxos_brain.skills.compiler import compile_recording, param_type_of
from voxos_brain.skills.recording import Narration, Recording

BUNDLE = "com.voxos.bench"


def ev(
    seq: int, kind: str, *, fp: dict[str, Any] | None = None, value: str | None = None, **kw: Any
) -> TeachEvent:
    body: dict[str, Any] = {
        "session_id": "t",
        "seq": seq,
        "t_ms": 1000 + seq * 1000,
        "kind": kind,
        "bundle_id": BUNDLE,
    }
    if fp is not None:
        body["target"] = {
            "fingerprint": fp,
            "frame": {"x": 0, "y": 0, "w": 10, "h": 10},
            "hit_checked": kw.pop("hit_checked", True),
            **({"value": kw.pop("before")} if "before" in kw else {}),
            **({"secure": True} if kw.pop("secure", False) else {}),
        }
    if value is not None:
        body["value"] = value
    body.update(kw)
    return TeachEvent.model_validate(body)


NAME = {"role": "AXTextField", "identifier": "form_name", "label": "Name"}
EMAIL = {"role": "AXTextField", "identifier": "form_email", "label": "Email"}
CATEGORY = {"role": "AXPopUpButton", "identifier": "form_category", "label": "Category"}
SAVE = {"role": "AXButton", "identifier": "form_save", "title": "Save"}


def form_recording(narration: list[Narration] | None = None) -> Recording:
    events = [
        ev(
            1,
            "set_value",
            fp=NAME,
            value="Kiran Rao",
            after={"target_value": "Kiran Rao", "target_present": True},
        ),
        ev(2, "set_value", fp=EMAIL, value="kiran@rao.example", after={"target_value": "kiran@rao.example"}),
        ev(3, "click", fp=CATEGORY, before="Individual", after={"target_value": "Individual"}),
        ev(4, "click", fp={"role": "AXMenuItem", "title": "Firm"}, after={"target_value": "Firm"}),
        ev(
            5,
            "click",
            fp=SAVE,
            after={
                "target_present": True,
                "appeared": [
                    {"role": "AXStaticText", "identifier": "form_saved_summary", "title": "Saved: Kiran Rao"}
                ],
                "appeared_text": ["Saved: Kiran Rao <kiran@rao.example>"],
                "state_hash": "h2",
            },
            before_hash="h1",
        ),
    ]
    return Recording(session_id="t", bundle_id=BUNDLE, app_name="VoxOS Test Bench", events=events,
                     narration=narration or [])  # fmt: skip


def test_form_demo_compiles_to_parameterised_steps() -> None:
    out = compile_recording(form_recording(), title="Add a client")
    s = out.skill
    assert [st.action.type for st in s.steps] == [
        ActionType.set_value,
        ActionType.set_value,
        ActionType.select_option,
        ActionType.click,
    ]
    assert [p.name for p in s.params] == ["name", "email", "category"]
    assert [p.type for p in s.params] == [SkillParamType.string, SkillParamType.email, SkillParamType.string]
    assert [p.example for p in s.params] == ["Kiran Rao", "kiran@rao.example", "Firm"]
    name_step = s.steps[0]
    assert name_step.action.value == "{name}"
    assert name_step.postcondition.type == ConditionType.element_value_equals
    assert name_step.postcondition.value == "{name}"
    select = s.steps[2]
    assert select.action.target is not None and select.action.target.fingerprint is not None
    assert select.action.target.fingerprint.identifier == "form_category"
    assert select.action.value == "{category}"
    assert select.postcondition.value == "{category}"
    save = s.steps[3]
    assert save.postcondition.type == ConditionType.element_exists
    assert save.postcondition.query is not None and save.postcondition.query.fingerprint is not None
    assert save.postcondition.query.fingerprint.identifier == "form_saved_summary"
    assert s.app.bundle_id == BUNDLE
    assert s.permissions.apps == [BUNDLE] and s.permissions.max_risk == Risk.low
    assert s.skill == "add_a_client" and s.version == 1 and s.title == "Add a client"
    assert s.status is not None and s.status.value == "draft"
    assert s.fingerprints is not None and "s4" in s.fingerprints
    for st in s.steps:
        assert st.postcondition is not None  # every step carries a postcondition


def test_narration_labels_the_next_action() -> None:
    rec = form_recording([Narration("pehle naam likho", 1800, 2100), Narration("ab save karo", 5800, 6000)])
    s = compile_recording(rec).skill
    assert s.steps[0].goal == "pehle naam likho"
    assert s.steps[1].goal.startswith("Type")  # no narration: an automatic label
    assert s.steps[3].goal == "ab save karo"
    assert s.title == "pehle naam likho"  # no title given: the first narration


def test_appeared_text_with_a_param_value_becomes_a_placeholder() -> None:
    events = [
        ev(1, "set_value", fp=NAME, value="Zoya", after={"target_value": "Zoya"}),
        ev(2, "click", fp={"role": "AXButton", "title": "Save"}, after={"appeared_text": ["Saved: Zoya"]}),
    ]
    s = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill
    post = s.steps[1].postcondition
    assert post.type == ConditionType.element_exists
    assert post.query is not None and post.query.title_contains == "Saved: {name}"


def test_toggle_keeps_its_before_value_as_precondition() -> None:
    sw = {"role": "AXCheckBox", "subrole": "AXSwitch", "identifier": "toggle_sync", "title": "Sync"}
    events = [ev(1, "click", fp=sw, before="0", after={"target_value": "1"})]
    st = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill.steps[0]
    assert st.precondition is not None and st.precondition.value == "0"
    assert st.postcondition.type == ConditionType.element_value_equals and st.postcondition.value == "1"


def test_secure_field_becomes_a_handoff_step_and_never_a_value() -> None:
    pw = {
        "role": "AXTextField",
        "subrole": "AXSecureTextField",
        "identifier": "form_password",
        "label": "Password",
    }
    events = [
        ev(1, "secure_focus", fp=pw, secure=True),
        ev(2, "click", fp=SAVE, after={"appeared_text": ["Saved"]}),
    ]
    out = compile_recording(Recording("t", BUNDLE, "Bench", events, []))
    st = out.skill.steps[0]
    assert st.action.type == ActionType.focus
    assert st.action.value is None
    assert out.skill.params == []
    assert "password" in st.goal.lower() or "yourself" in st.goal.lower()
    dumped = out.skill.model_dump_json()
    assert "AXSecureTextField" in dumped


def test_popup_click_without_a_menu_item_is_a_plain_click() -> None:
    events = [ev(1, "click", fp=CATEGORY, after={"appeared_text": ["Individual", "Company", "Firm"]})]
    st = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill.steps[0]
    assert st.action.type == ActionType.click


def test_same_value_shares_one_param_and_duplicate_labels_get_suffixes() -> None:
    other_name = {"role": "AXTextField", "identifier": "billing_name", "label": "Name"}
    events = [
        ev(1, "set_value", fp=NAME, value="Asha", after={"target_value": "Asha"}),
        ev(2, "set_value", fp=other_name, value="Asha", after={"target_value": "Asha"}),
        ev(
            3,
            "set_value",
            fp={**other_name, "identifier": "ship_name"},
            value="Ravi",
            after={"target_value": "Ravi"},
        ),
    ]
    s = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill
    assert [p.name for p in s.params] == ["name", "name_2"]
    assert s.steps[1].action.value == "{name}"
    assert s.steps[2].action.value == "{name_2}"


def test_high_risk_verbs_make_the_step_and_the_skill_high_risk() -> None:
    events = [
        ev(
            1,
            "click",
            fp={"role": "AXButton", "identifier": "submit", "title": "Submit return"},
            after={"appeared_text": ["Filed"]},
        )
    ]
    s = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill
    assert s.steps[0].risk == Risk.high and s.steps[0].reversible is False
    assert s.permissions.max_risk == Risk.high


def test_other_apps_unsupported_and_unchecked_hits_are_warned_about() -> None:
    events = [
        ev(1, "other_app", note="com.apple.Safari"),
        ev(2, "unsupported", note="drag"),
        ev(3, "click", fp=SAVE, hit_checked=False, after={"appeared_text": ["Saved"]}),
    ]
    out = compile_recording(Recording("t", BUNDLE, "Bench", events, []))
    assert len(out.skill.steps) == 1
    assert any("Safari" in w for w in out.warnings)
    assert any("drag" in w for w in out.warnings)
    assert "s1" in out.step_warnings


def test_no_observable_change_falls_back_to_screen_changed_with_a_warning() -> None:
    events = [ev(1, "key_combo", keys=["cmd", "s"], before_hash="a", after={"state_hash": "b"})]
    out = compile_recording(Recording("t", BUNDLE, "Bench", events, []))
    st = out.skill.steps[0]
    assert st.action.type == ActionType.key_combo and st.action.keys == ["cmd", "s"]
    assert st.action.bundle_id == BUNDLE  # untargeted keys always name the app
    assert st.postcondition.type == ConditionType.screen_changed
    assert "s1" in out.step_warnings


def test_empty_recording_is_an_error() -> None:
    with pytest.raises(ValueError):
        compile_recording(Recording("t", BUNDLE, "Bench", [ev(1, "other_app")], []))


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ("a@b.example", SkillParamType.email),
        ("27AAPFU0939F1ZV", SkillParamType.gstin),
        ("AAPFU0939F", SkillParamType.pan),
        ("9876543210", SkillParamType.phone),
        ("2026-03-15", SkillParamType.date),
        ("15/03/2026", SkillParamType.date),
        ("March 2026", SkillParamType.month),
        ("1200.50", SkillParamType.number),
        ("Asha Traders", SkillParamType.string),
    ],
)
def test_param_types(value: str, kind: SkillParamType) -> None:
    assert param_type_of(value) == kind


def test_bind_fills_placeholders_and_escapes_patterns() -> None:
    s = compile_recording(form_recording()).skill
    steps = bind_steps(s, {"name": "A.B (x)", "email": "x@y.example", "category": "Company"})
    assert steps[0].action.value == "A.B (x)"
    assert steps[0].postcondition.value == "A.B (x)"
    assert steps[2].action.value == "Company"
    with pytest.raises(BindError):
        bind_steps(s, {"name": "only one"})
    with pytest.raises(BindError):
        bind_steps(s, {"name": "a", "email": "b@c.example", "category": "d", "extra": "e"})


def test_bind_uses_examples_for_fixed_params() -> None:
    s = compile_recording(form_recording()).skill
    steps = bind_steps(s, {"name": "N", "email": "e@f.example"}, defaults_from_examples=True)
    assert steps[2].action.value == "Firm"


def test_click_then_double_click_on_the_same_target_is_one_double_click() -> None:
    row = {"role": "AXRow", "identifier": "client_1", "label": "Asha Traders"}
    events = [
        ev(1, "click", fp=row, before_hash="a", after={"state_hash": "b"}),
        ev(2, "double_click", fp=row, after={"appeared": [{"identifier": "detail_title"}]}),
    ]
    s = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill
    assert [st.action.type for st in s.steps] == [ActionType.double_click]


def test_action_menu_items_stay_clicks() -> None:
    menu = {"role": "AXMenuButton", "identifier": "menu_actions", "title": "Actions"}
    events = [
        ev(1, "click", fp=menu, after={"appeared": [{"role": "AXMenuItem", "identifier": "menu_export"}]}),
        ev(2, "click", fp={"role": "AXMenuItem", "identifier": "menu_export", "title": "Export"},
           after={"appeared_text": ["Last: export"], "target_present": False}),
    ]  # fmt: skip
    s = compile_recording(Recording("t", BUNDLE, "Bench", events, [])).skill
    assert [st.action.type for st in s.steps] == [ActionType.click, ActionType.click]
    assert s.params == []


def test_a_focus_click_before_typing_is_folded_into_the_set_value() -> None:
    events = [
        ev(1, "click", fp=NAME, after={"state_hash": "b"}),
        ev(2, "set_value", fp=NAME, value="Kiran", after={"target_value": "Kiran"}),
    ]
    rec = Recording("t", BUNDLE, "Bench", events, [Narration("type the name", 1500, 1700)])
    s = compile_recording(rec).skill
    assert [st.action.type for st in s.steps] == [ActionType.set_value]
    assert s.steps[0].goal == "type the name"  # narration before the click labels the typing


def test_an_appeared_element_check_also_needs_its_parameterised_text() -> None:
    # In a batch, row 2's "Saved: …" check must not pass on row 1's summary (ADR-0017).
    post = compile_recording(form_recording()).skill.steps[-1].postcondition
    assert post.query is not None and post.query.fingerprint is not None
    assert post.query.fingerprint.identifier == "form_saved_summary"
    assert post.query.title_contains == "Saved: {name}"
    assert post.query.fingerprint.title == "Saved: {name}"  # kept for self-healing


def test_static_text_target_keeps_its_text() -> None:
    # A static text's text is its AX value: the fingerprint and the goal must carry it (S14 flag_context).
    target = {"role": "AXStaticText", "identifier": "menus_context_target", "path": "W/AXStaticText[1]"}
    rec = Recording("t", BUNDLE, "Bench", [
        ev(1, "right_click", fp=target, before="Right-click this client",
           after={"appeared": [{"identifier": "ctx"}]}),
    ], [])  # fmt: skip
    st = compile_recording(rec).skill.steps[0]
    fp = st.action.target.fingerprint  # type: ignore[union-attr]
    assert fp is not None and fp.title == "Right-click this client"
    assert "Right-click this client" in st.goal and "menus_context_target" not in st.goal
