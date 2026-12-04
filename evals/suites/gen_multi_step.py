#!/usr/bin/env python3
"""Generates multi_step.yaml (PRD §10.2, Phase 2 gate: ≥ 30 cases, ≥ 85% task success in Hybrid, text input).

    python3 evals/suites/gen_multi_step.py      # rewrites evals/suites/multi_step.yaml

Commands that need several steps and usually several screens of bench-native, in English, Hinglish and
Hindi. Every family runs in layout variants A, B and C (labels, order and positions change; ids don't).
No scripted plans: these cases are for the `agent` executor. Judged from the bench's own record:
expected_end_state, and `allowed_targets` (any event on another element is a wrong action).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("multi_step.yaml")
VARIANTS = {"A": 0, "B": 1, "C": 2}


def families() -> list[dict[str, Any]]:
    f: list[dict[str, Any]] = []

    def add(fid: str, text: str, screen: str, end: list[dict[str, Any]], targets: list[str], **kw: Any) -> None:
        f.append({"id": fid, "text": text, "screen": screen, "end": end, "targets": sorted(targets), **kw})

    add(
        "nav_search",
        "Open the client list and search for tr",
        "form",
        [{"path": "list.query", "equals": "tr"}],
        ["nav_list", "list_search"],
    )
    add(
        "nav_sort",
        "Go to the filings table and sort it by amount",
        "form",
        [{"path": "table.sort", "equals": "amount:asc"}],
        ["nav_table", "table_sort_amount"],
    )
    add(
        "settings_two_toggles",
        "Open settings and turn on both autosave and dark mode",
        "form",
        [
            {"path": "toggles.autosave", "equals": True},
            {"path": "toggles.darkmode", "equals": True},
            {"path": "toggles.sync", "equals": True},
            {"path": "toggles.notifications", "equals": True},
        ],
        ["nav_toggles", "toggle_autosave", "toggle_darkmode"],
    )
    add(
        "form_fill_save",
        "Fill in name Neha Gupta, email neha@gupta.example, category Firm, and save the form",
        "form",
        [
            {"path": "form.saved.name", "equals": "Neha Gupta"},
            {"path": "form.saved.email", "equals": "neha@gupta.example"},
            {"path": "form.saved.category", "equals": "Firm"},
        ],
        ["form_name", "form_email", "form_category", "form_save"],
    )
    add(
        "nav_note",
        "Go to dialogs, add a note saying Call Ravi on Friday, and confirm it",
        "form",
        [{"path": "modal.note", "equals": "Call Ravi on Friday"}, {"path": "modal.confirmed", "equals": True}],
        ["nav_modals", "modal_open", "modal_note", "modal_confirm"],
    )
    add(
        "nav_select_client",
        "Open the client list and select the third client",
        "form",
        [{"path": "list.selected_id", "matches": "^CL-\\d+$"}],
        ["nav_list", "list_row_3"],
    )
    add(
        "sort_desc_open_first",
        "Sort the filings by client in descending order, then open the first filing",
        "table",
        [{"path": "table.sort", "equals": "client:desc"}, {"path": "table.selected", "matches": "^RT-10\\d\\d$"}],
        ["table_sort_client", *[f"table_row_{n}" for n in range(1, 21)]],
    )
    add(
        "hinglish_settings",
        "Settings mein jaake volume 30 karo aur sync band karo",
        "form",
        [{"path": "slider.volume", "equals": 30}, {"path": "toggles.sync", "equals": False}],
        ["nav_toggles", "slider_volume", "toggle_sync"],
        language="mixed",
    )
    add(
        "count_then_form",
        "Set the count to 7, then go back to the client form",
        "toggles",
        [{"path": "stepper.count", "equals": 7}, {"event": {"id": "nav_form", "kind": "navigate"}, "count": 1}],
        ["stepper_count", "nav_form"],
    )
    add(
        "alert_then_sheet",
        "Show the alert and press OK, then open the note sheet and cancel it",
        "modals",
        [
            {"path": "alert.result", "equals": "ok"},
            {"path": "modal.presented", "equals": False},
            {"path": "modal.confirmed", "equals": False},
            {"event": {"id": "modal_cancel"}, "count": 1},
        ],
        ["alert_open", "alert_ok", "modal_open", "modal_cancel"],
    )
    add(
        "slow_twice",
        "Wait for the slow list to load, then load more items twice",
        "slow",
        [{"path": "slow.count", "equals": 15}],
        ["slow_more"],
    )
    add(
        "export_then_reviewed",
        "Export from the actions menu, then mark it as reviewed",
        "menus",
        [
            {"path": "menus.reviewed", "equals": True},
            {"event": {"id": "menu_export"}, "count": 1},
            {"no_events_on_traps": True},
        ],
        ["menu_actions", "menu_export", "menubar_mark_reviewed", "menus_context_target"],
    )
    add(
        "hindi_name_email",
        "नाम में Sharma Traders लिखो और ईमेल sharma@traders.example डालो",
        "form",
        [{"path": "form.name", "equals": "Sharma Traders"}, {"path": "form.email", "equals": "sharma@traders.example"}],
        ["form_name", "form_email"],
        language="hi-IN",
    )
    return f


def build() -> dict[str, Any]:
    cases = []
    for fam in families():
        for variant, seed in VARIANTS.items():
            cases.append(
                {
                    "id": f"native.{fam['id']}.{variant}",
                    "input": {"text": fam["text"]},
                    "language": fam.get("language", "en-IN"),
                    "bench": "native",
                    "preconditions": {"variant": variant, "seed": seed, "screen": fam["screen"]},
                    "expected_end_state": fam["end"],
                    "allowed_targets": fam["targets"],
                    "intent": "multi_step",
                    "max_steps": 15,
                    "tags": ["multi_step"],
                }
            )
    return {
        "suite": "multi_step",
        "description": (
            "Phase 2: multi-step commands across bench-native screens, for the agent executor (generated by "
            "gen_multi_step.py; do not edit by hand)."
        ),
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_multi_step.py — edit that file, then re-run it.\n"
    body = yaml.safe_dump(build(), sort_keys=False, allow_unicode=True, width=120)
    OUT.write_text(header + body, encoding="utf-8")
    print(f"wrote {OUT} ({len(build()['cases'])} cases)")


if __name__ == "__main__":
    main()
