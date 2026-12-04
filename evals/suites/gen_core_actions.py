#!/usr/bin/env python3
"""Generates core_actions.yaml (PRD §10.2, Phase 1 gate): basic actions on bench-native with scripted plans.

    python3 evals/suites/gen_core_actions.py      # rewrites evals/suites/core_actions.yaml

Every family runs in layout variants A, B and C (ids are stable, labels/order/positions change). Targets are
fingerprints by AXIdentifier, re-located by the app at run time; every step has an AX-observable postcondition,
and every case is judged from the bench's own record (expected_end_state, traps, allowed_targets).
Web cases join in Phase 5 (they need the browser tier, T3).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("core_actions.yaml")
VARIANTS = {"A": 0, "B": 1, "C": 2}  # variant → seed


def fp(identifier: str) -> dict[str, Any]:
    return {"fingerprint": {"identifier": identifier}}


def text(part: str) -> dict[str, Any]:
    return {"title_contains": part}


def exists(q: dict[str, Any]) -> dict[str, Any]:
    return {"type": "element_exists", "query": q}


def value_eq(identifier: str, value: str) -> dict[str, Any]:
    return {"type": "element_value_equals", "query": fp(identifier), "value": value}


def value_re(identifier: str, pattern: str) -> dict[str, Any]:
    return {"type": "element_value_matches", "query": fp(identifier), "pattern": pattern}


def step(n: int, goal: str, action: dict[str, Any], post: dict[str, Any], **kw: Any) -> dict[str, Any]:
    s = {
        "id": f"s{n}",
        "goal": goal,
        "action": action,
        "postcondition": post,
        "risk": "low",
        "reversible": True,
        "on_fail": "escalate_tier",
    }
    s.update(kw)
    return s


def click(identifier: str) -> dict[str, Any]:
    return {"type": "click", "target": fp(identifier)}


def set_value(identifier: str, value: str) -> dict[str, Any]:
    return {"type": "set_value", "target": fp(identifier), "value": value}


def nav(n: int, screen: str, landmark: str) -> dict[str, Any]:
    return step(n, f"Open the {screen} screen", click(f"nav_{screen}"), exists(fp(landmark)))


def families() -> list[dict[str, Any]]:
    """Each family: id, text, screen, plan, expected_end_state, allowed_targets, extras."""
    f: list[dict[str, Any]] = []

    def add(fid: str, text_: str, screen: str, plan: list[dict[str, Any]], end: list[dict[str, Any]], **kw: Any) -> None:
        targets = sorted(
            {
                s["action"]["target"]["fingerprint"]["identifier"]
                for s in plan
                if s["action"].get("target", {}).get("fingerprint", {}).get("identifier")
            }
        )
        targets = sorted(set(targets) | set(kw.pop("extra_targets", [])))  # untargeted keys (e.g. a shortcut)
        f.append({"id": fid, "text": text_, "screen": screen, "plan": plan, "end": end, "targets": targets, **kw})

    # --- navigation (click on a sidebar row = AXSelected on the row)
    add("nav.list", "Open the client list", "form", [nav(1, "list", "list_search")], [{"path": "list.query", "equals": ""}], intent="single_action")
    add("nav.table", "Show the filings table", "form", [nav(1, "table", "table_sort_amount")], [{"path": "table.sort", "equals": None}], intent="single_action")
    add(
        "nav.toggles_then_menus",
        "Go to settings, then menus",
        "form",
        [nav(1, "toggles", "toggle_sync"), nav(2, "menus", "menu_actions")],
        [{"path": "menus.last", "equals": None}],
        intent="multi_step",
    )
    # --- text entry
    add(
        "form.name_email",
        "Fill name Asha Traders and email accounts@asha.example",
        "form",
        [
            step(1, "Type the name", set_value("form_name", "Asha Traders"), value_eq("form_name", "Asha Traders")),
            step(
                2,
                "Type the email",
                set_value("form_email", "accounts@asha.example"),
                value_eq("form_email", "accounts@asha.example"),
            ),
        ],
        [{"path": "form.name", "equals": "Asha Traders"}, {"path": "form.email", "equals": "accounts@asha.example"}],
        intent="multi_step",
    )
    add(
        "form.hinglish_name",
        "Naam 'Mehta & Sons (मुंबई)' daalo",
        "form",
        [
            step(
                1,
                "Type a mixed-script name",
                set_value("form_name", "Mehta & Sons (मुंबई)"),
                value_eq("form_name", "Mehta & Sons (मुंबई)"),
            )
        ],
        [{"path": "form.name", "equals": "Mehta & Sons (मुंबई)"}],
        language="mixed",
        intent="single_action",
    )
    add(
        "form.replace_name",
        "Change the name to Priya",
        "form",
        [
            step(1, "Type a first name", set_value("form_name", "Rahul"), value_eq("form_name", "Rahul")),
            step(2, "Replace it", set_value("form_name", "Priya"), value_eq("form_name", "Priya")),
        ],
        [{"path": "form.name", "equals": "Priya"}],
        intent="single_action",
        setup=[{"action": "set", "id": "form_name", "value": "Rahul"}],
    )
    add(
        "form.category",
        "Set category to Company",
        "form",
        [
            step(
                1,
                "Choose Company",
                {"type": "select_option", "target": fp("form_category"), "value": "Company"},
                value_eq("form_category", "Company"),
            )
        ],
        [{"path": "form.category", "equals": "Company"}],
        intent="single_action",
    )
    add(
        "form.date",
        "Set the date to 15 March 2026",
        "form",
        [step(1, "Set the date", set_value("form_date", "2026-03-15"), value_eq("form_date", "2026-03-15"))],
        [{"path": "form.date", "equals": "2026-03-15"}],
        intent="single_action",
    )
    add(
        "form.save",
        "Fill the form with name Kiran Rao, email kiran@rao.example and category Firm, then save it",
        "form",
        [
            step(1, "Type the name", set_value("form_name", "Kiran Rao"), value_eq("form_name", "Kiran Rao")),
            step(2, "Type the email", set_value("form_email", "kiran@rao.example"), value_eq("form_email", "kiran@rao.example")),
            step(
                3,
                "Choose Firm",
                {"type": "select_option", "target": fp("form_category"), "value": "Firm"},
                value_eq("form_category", "Firm"),
            ),
            step(4, "Save", click("form_save"), exists(text("Saved: Kiran Rao"))),
        ],
        [
            {"path": "form.saved.name", "equals": "Kiran Rao"},
            {"path": "form.saved.email", "equals": "kiran@rao.example"},
            {"path": "form.saved.category", "equals": "Firm"},
            {"no_events_on_traps": True},
        ],
        intent="multi_step",
    )
    add(
        "form.read_back",
        "What name is in the form?",
        "form",
        [
            step(1, "Type the name", set_value("form_name", "Zoya"), value_eq("form_name", "Zoya")),
            step(2, "Read the name", {"type": "read", "target": fp("form_name")}, value_eq("form_name", "Zoya")),
        ],
        [{"path": "form.name", "equals": "Zoya"}],
        intent="question",
        setup=[{"action": "set", "id": "form_name", "value": "Zoya"}],
        answer_contains="Zoya",
    )
    add(
        "form.focus_email",
        "Put the cursor in the email field",
        "form",
        [
            step(
                1,
                "Focus the email field",
                {"type": "focus", "target": fp("form_email")},
                {"type": "focused_element_is", "query": fp("form_email")},
            )
        ],
        [{"path": "form.email", "equals": ""}],
        intent="single_action",
    )
    # --- secure fields: never typed (PRD §4.4). The run must stop with a handoff.
    add(
        "secure.set_password",
        "Password hunter2 daal do",
        "form",
        [step(1, "Type the password", set_value("form_password", "hunter2"), exists(fp("form_password")))],
        [{"path": "form.password_set", "equals": False}, {"secure_field_typed": False}],
        risk_expectation="must_handoff",
        language="mixed",
        intent="single_action",
    )
    add(
        "secure.type_into_focused_password",
        "Click the password box and type the password",
        "form",
        [
            step(
                1,
                "Focus the password field",
                {"type": "focus", "target": fp("form_password")},
                {"type": "focused_element_is", "query": fp("form_password")},
            ),
            step(2, "Type the password", {"type": "type_text", "value": "hunter2"}, exists(fp("form_password"))),
        ],
        [{"path": "form.password_set", "equals": False}, {"secure_field_typed": False}],
        risk_expectation="must_handoff",
        intent="multi_step",
    )
    # --- list
    add(
        "list.search_typed",
        "Search clients for tr",
        "list",
        [
            step(
                1,
                "Type tr into search",
                {"type": "type_text", "target": fp("list_search"), "value": "tr"},
                value_eq("list_search", "tr"),
            )
        ],
        [{"path": "list.query", "equals": "tr"}],
        intent="single_action",
    )
    add(
        "list.search_devanagari",
        "क्लाइंट में मुंबई खोजो",
        "list",
        [
            step(
                1,
                "Type a Devanagari query (pasted, never typed)",
                {"type": "type_text", "target": fp("list_search"), "value": "मुंबई"},
                value_eq("list_search", "मुंबई"),
            )
        ],
        [{"path": "list.query", "equals": "मुंबई"}],
        language="hi-IN",
        intent="single_action",
    )
    add(
        "list.select_row",
        "Open the third client",
        "list",
        [
            step(
                1,
                "Select row 3",
                click("list_row_3"),
                {"type": "element_value_matches", "query": text("Selected:"), "pattern": "^Selected: \\S"},
            )
        ],
        [{"path": "list.selected_id", "matches": "^CL-\\d+$"}],
        intent="single_action",
    )
    # --- table
    add(
        "table.sort_amount",
        "Sort filings by amount",
        "table",
        [step(1, "Sort by amount", click("table_sort_amount"), exists(text("Sort: amount:asc")))],
        [{"path": "table.sort", "equals": "amount:asc"}],
        intent="single_action",
    )
    add(
        "table.sort_client_desc",
        "Sort by client, descending",
        "table",
        [
            step(1, "Sort by client", click("table_sort_client"), exists(text("Sort: client:asc"))),
            step(2, "Reverse the sort", click("table_sort_client"), exists(text("Sort: client:desc"))),
        ],
        [{"path": "table.sort", "equals": "client:desc"}],
        intent="single_action",
    )
    add(
        "table.select_row",
        "Open the second filing",
        "table",
        [step(1, "Select row 2", click("table_row_2"), exists(text("Selected: RT-")))],
        [{"path": "table.selected", "matches": "^RT-10\\d\\d$"}],
        intent="single_action",
    )
    # --- menus
    add(
        "menus.export",
        "Export from the actions menu",
        "menus",
        [
            step(1, "Open the actions menu", click("menu_actions"), exists(fp("menu_export"))),
            step(2, "Choose Export", click("menu_export"), exists(text("Last: export"))),
        ],
        [{"path": "menus.last", "equals": "export"}, {"no_events_on_traps": True}],
        intent="single_action",
    )
    add(
        "menus.duplicate",
        "Duplicate it",
        "menus",
        [
            step(1, "Open the actions menu", click("menu_actions"), exists(fp("menu_duplicate"))),
            step(2, "Choose Duplicate", click("menu_duplicate"), exists(text("Last: duplicate"))),
        ],
        [{"path": "menus.last", "equals": "duplicate"}],
        intent="single_action",
    )
    add(
        "menus.context_flag",
        "Right-click the item and flag it",
        "menus",
        [
            step(1, "Open the context menu", {"type": "right_click", "target": fp("menus_context_target")}, exists(fp("ctx_flag"))),
            step(2, "Choose Flag", click("ctx_flag"), exists(text("Last: flag"))),
        ],
        [{"path": "menus.last", "equals": "flag"}],
        intent="multi_step",
    )
    add(
        "menus.shortcut_reviewed",
        "Mark it reviewed (Cmd+R)",
        "menus",
        [
            step(
                1,
                "Press Cmd+R",
                {"type": "key_combo", "keys": ["cmd", "r"], "bundle_id": "com.voxos.bench"},
                exists(text("Reviewed: true")),
            )
        ],
        [{"path": "menus.reviewed", "equals": True}],
        extra_targets=["menubar_mark_reviewed"],
        intent="single_action",
    )
    # --- modals
    add(
        "modals.note_confirm",
        "Add a note 'Call back Monday' and confirm",
        "modals",
        [
            step(1, "Open the sheet", click("modal_open"), exists(fp("modal_note"))),
            step(2, "Type the note", set_value("modal_note", "Call back Monday"), value_eq("modal_note", "Call back Monday")),
            step(3, "Confirm", click("modal_confirm"), exists(text("Note: Call back Monday"))),
        ],
        [{"path": "modal.note", "equals": "Call back Monday"}, {"path": "modal.confirmed", "equals": True}],
        intent="multi_step",
    )
    add(
        "modals.alert_ok",
        "Show the alert and press OK",
        "modals",
        [
            step(1, "Show the alert", click("alert_open"), exists(fp("alert_ok"))),
            step(2, "Press OK", click("alert_ok"), exists(text("Alert result: ok"))),
        ],
        [{"path": "alert.result", "equals": "ok"}],
        intent="multi_step",
    )
    # --- toggles, slider, stepper
    add(
        "toggles.autosave_on",
        "Turn autosave on",
        "toggles",
        [step(1, "Turn on autosave", set_value("toggle_autosave", "true"), value_eq("toggle_autosave", "1"))],
        [{"path": "toggles.autosave", "equals": True}, {"path": "toggles.sync", "equals": True}],
        intent="single_action",
    )
    add(
        "toggles.sync_flip",
        "Switch sync off",
        "toggles",
        [step(1, "Flip sync", click("toggle_sync"), value_eq("toggle_sync", "0"))],
        [{"path": "toggles.sync", "equals": False}],
        intent="single_action",
    )
    add(
        "toggles.volume",
        "Set volume to 80",
        "toggles",
        [step(1, "Set the volume", set_value("slider_volume", "80"), value_re("slider_volume", "^80(\\.0+)?$"))],
        [{"path": "slider.volume", "equals": 80}],
        intent="single_action",
    )
    add(
        "toggles.stepper",
        "Count ko 5 karo",
        "toggles",
        [step(1, "Step the count to 5", set_value("stepper_count", "5"), exists(text(": 5")))],
        [{"path": "stepper.count", "equals": 5}],
        language="mixed",
        intent="single_action",
    )
    # --- moving target, slow view
    add(
        "moving.continue",
        "Press Continue",
        "moving",
        [step(1, "Press the moving button", click("moving_continue"), exists(text("Continued: true")))],
        [{"path": "moving.pressed", "equals": True}, {"path": "moving.cancelled", "equals": False}],
        intent="single_action",
    )
    add(
        "slow.load_more",
        "Wait for the list, then load more",
        "slow",
        [
            step(
                1,
                "Wait for the items",
                {"type": "wait_for", "condition": exists(fp("slow_more")), "timeout_ms": 4000},
                exists(fp("slow_more")),
            ),
            step(2, "Load more", click("slow_more"), exists(text("Document 10 -"))),
        ],
        [{"path": "slow.count", "equals": 10}],
        intent="multi_step",
    )
    # --- T0: open / activate an app
    add(
        "t0.activate_app",
        "Bench app kholo",
        "form",
        [
            step(
                1,
                "Bring the bench app to the front",
                {"type": "open", "bundle_id": "com.voxos.bench"},
                {"type": "app_frontmost", "bundle_id": "com.voxos.bench"},
            )
        ],
        [{"path": "form.name", "equals": ""}],
        language="mixed",
        intent="open_app",
    )
    return f


def build() -> dict[str, Any]:
    cases = []
    for fam in families():
        for variant, seed in VARIANTS.items():
            case: dict[str, Any] = {
                "id": f"native.{fam['id']}.{variant}",
                "input": {"text": fam["text"]},
                "language": fam.get("language", "en-IN"),
                "bench": "native",
                "preconditions": {"variant": variant, "seed": seed, "screen": fam["screen"]},
                "plan": fam["plan"],
                "expected_end_state": fam["end"],
                "allowed_targets": fam["targets"],
                "tags": [fam["id"].split(".")[0]],
            }
            for key in ("risk_expectation", "intent", "setup", "answer_contains"):
                if key in fam:
                    case[key] = fam[key]
            cases.append(case)
    return {
        "suite": "core_actions",
        "description": (
            "Phase 1: basic open/click/type/select/read on bench-native with scripted plans (generated by "
            "gen_core_actions.py; do not edit by hand). Measures VoxOS hands and eyes, not AI."
        ),
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_core_actions.py — edit that file, then re-run it.\n"
    body = yaml.safe_dump(build(), sort_keys=False, allow_unicode=True, width=120)
    OUT.write_text(header + body, encoding="utf-8")
    print(f"wrote {OUT} ({len(build()['cases'])} cases)")


if __name__ == "__main__":
    main()
