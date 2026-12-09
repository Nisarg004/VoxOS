#!/usr/bin/env python3
"""Generates teach_replay.yaml (PRD §12 Phase 6 gate: teach → replay ≥ 95 % on 10 taught bench tasks).

    python3 evals/suites/gen_teach_replay.py      # rewrites evals/suites/teach_replay.yaml

Each case is taught once on bench-native by the teach executor's demonstrator (plain HID input from the eval
process, narrated), validated in watch mode, then replayed with **new parameter values** on a reset bench; only
the replay is judged, from the bench's own record. Since S14 the replay starts from a spoken command
(`input.text` = `teach.command`): the skill is matched and its parameters filled from the command (one small
planner-model call), and they must equal the case's values. Variant A; layout variants B/C are `self_heal`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("teach_replay.yaml")


def nar(text: str) -> dict[str, Any]:
    return {"do": "narrate", "text": text}


def click(i: str) -> dict[str, Any]:
    return {"do": "click", "id": i}


def type_(i: str, v: str) -> dict[str, Any]:
    return {"do": "type", "id": i, "value": v}


def select(i: str, v: str) -> dict[str, Any]:
    return {"do": "select", "id": i, "value": v}


# The spoken command that asks for each taught task with its replay values (S14: command → skill; the agent
# executor plans the same commands from scratch for the replay-vs-first-plan latency comparison).
COMMANDS = {
    "add_client": "Add a client named Ravi Kumar, email ravi@kumar.example, category Company",
    "name_email": "Fill in a contact: name Mehta & Sons, email hello@mehta.example",
    "set_category": "Change the category to Firm",
    "search_clients": "Search the client list for as",
    "sort_by_amount": "Sort filings by amount",
    "sync_off": "Turn off sync",
    "autosave_on": "Turn on autosave",
    "export": "Export from the actions menu",
    "flag_context": "Flag with the context menu",
    "note": "Add a note: Send GST documents",
}


def case(
    cid: str, title: str, screen: str, demo: list[dict[str, Any]], params: dict[str, str], end: list[dict[str, Any]],
    targets: list[str], setup: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:  # fmt: skip
    c: dict[str, Any] = {
        "id": f"teach.{cid}",
        "input": {"text": COMMANDS[cid]},
        "language": "en-IN",
        "bench": "native",
        "preconditions": {"variant": "A", "seed": 0, "screen": screen},
        "teach": {"title": title, "demo": demo, "params": params, "command": COMMANDS[cid]},
        "expected_end_state": [*end, {"no_events_on_traps": True}],
        "allowed_targets": sorted(targets),
        "max_steps": 12,
        "tags": ["teach"],
    }
    if setup:
        c["setup"] = setup
    return c


def cases() -> list[dict[str, Any]]:
    return [
        case(
            "add_client", "Add a client", "form",
            [nar("Type the client's name"), type_("form_name", "Kiran Rao"), nar("then the email"),
             type_("form_email", "kiran@rao.example"), nar("pick the category"), select("form_category", "Firm"),
             nar("and save"), click("form_save")],
            {"form_name": "Ravi Kumar", "form_email": "ravi@kumar.example", "form_category": "Company"},
            [{"path": "form.saved.name", "equals": "Ravi Kumar"},
             {"path": "form.saved.email", "equals": "ravi@kumar.example"},
             {"path": "form.saved.category", "equals": "Company"}],
            ["form_name", "form_email", "form_category", "form_save"],
        ),
        case(
            "name_email", "Fill in a contact", "form",
            [type_("form_name", "Asha Traders"), type_("form_email", "accounts@asha.example")],
            {"form_name": "Mehta & Sons", "form_email": "hello@mehta.example"},
            [{"path": "form.name", "equals": "Mehta & Sons"}, {"path": "form.email", "equals": "hello@mehta.example"}],
            ["form_name", "form_email"],
        ),
        case(
            "set_category", "Change the category", "form",
            [nar("set the category"), select("form_category", "Company")],
            {"form_category": "Firm"},
            [{"path": "form.category", "equals": "Firm"}],
            ["form_category"],
        ),
        case(
            "search_clients", "Search the client list", "form",
            [nar("open the client list"), click("nav_list"), nar("search for a client"), type_("list_search", "tr")],
            {"list_search": "as"},
            [{"path": "list.query", "equals": "as"}],
            ["nav_list", "list_search"],
        ),
        case(
            "sort_by_amount", "Sort filings by amount", "form",
            [click("nav_table"), nar("sort by amount"), click("table_sort_amount")],
            {},
            [{"path": "table.sort", "equals": "amount:asc"}],
            ["nav_table", "table_sort_amount"],
        ),
        case(
            "sync_off", "Turn off sync", "form",
            [nar("go to settings"), click("nav_toggles"), nar("switch sync off"), click("toggle_sync")],
            {},
            [{"path": "toggles.sync", "equals": False}],
            ["nav_toggles", "toggle_sync"],
        ),
        case(
            "autosave_on", "Turn on autosave", "toggles",
            [click("toggle_autosave")],
            {},
            [{"path": "toggles.autosave", "equals": True}],
            ["toggle_autosave"],
        ),
        case(
            "export", "Export from the actions menu", "menus",
            [nar("open the actions menu"), click("menu_actions"), nar("and export"), click("menu_export")],
            {},
            [{"path": "menus.last", "equals": "export"}],
            ["menu_actions", "menu_export"],
        ),
        case(
            "flag_context", "Flag with the context menu", "menus",
            [{"do": "right_click", "id": "menus_context_target"}, click("ctx_flag")],
            {},
            [{"path": "menus.last", "equals": "flag"}],
            ["menus_context_target", "ctx_flag"],
        ),
        case(
            "note", "Add a note", "modals",
            [nar("open the note sheet"), click("modal_open"), nar("write the note"),
             type_("modal_note", "Call back Monday"), nar("confirm it"), click("modal_confirm")],
            {"modal_note": "Send GST documents"},
            [{"path": "modal.note", "equals": "Send GST documents"}, {"path": "modal.confirmed", "equals": True}],
            ["modal_open", "modal_note", "modal_confirm"],
        ),
    ]  # fmt: skip


def build() -> dict[str, Any]:
    return {
        "suite": "teach_replay",
        "description": "Phase 6: taught bench tasks, replayed with new values (generated by gen_teach_replay.py; "
        "do not edit by hand).",
        "cases": cases(),
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_teach_replay.py — edit that file, then re-run it.\n"
    OUT.write_text(header + yaml.safe_dump(build(), sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
