#!/usr/bin/env python3
"""Generates hinglish_commands.yaml (PRD §10.2, Phase 3 gate: ≥ 40 cases, audio + text, ≥ 85% task success).

    python3 evals/suites/gen_hinglish_commands.py      # rewrites evals/suites/hinglish_commands.yaml

Hinglish (Roman script, as people type it) and Hindi (Devanagari) commands on bench-native, each in layout
variants A, B and C. Every case has `input.text` (the `agent` executor) and `input.audio` (the `audio`
executor: the clip goes through Sarvam STT and the L0 voice loop, and confirmations are answered by voice).

Audio fixtures are SYNTHETIC until people record them (ADR-0009): each variant uses another Bulbul voice
(A shubh, B priya, C rahul) and B adds office noise. Render them with `voxos-eval audio gen-commands`.
Judged from the bench's own record, like every suite.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("hinglish_commands.yaml")
VARIANTS = {"A": (0, "shubh", "quiet"), "B": (1, "priya", "office"), "C": (2, "rahul", "quiet")}


def families() -> list[dict[str, Any]]:
    f: list[dict[str, Any]] = []

    def add(
        fid: str, text: str, screen: str, end: list[dict[str, Any]], targets: list[str], **kw: Any
    ) -> None:
        f.append({"id": fid, "text": text, "screen": screen, "end": end, "targets": sorted(targets), **kw})

    nav = {"event": {"id": "nav_list", "kind": "navigate"}, "count": 1}
    add("nav_list", "Client list kholo", "form", [nav], ["nav_list"], intent="single_action")
    add(
        "settings_autosave",
        "Settings mein jaake autosave on karo",
        "form",
        [{"path": "toggles.autosave", "equals": True}],
        ["nav_toggles", "toggle_autosave"],
        intent="multi_step",
    )
    add(
        "sync_off_hi",
        "सिंक बंद कर दो",
        "toggles",
        [{"path": "toggles.sync", "equals": False}],
        ["toggle_sync"],
        language="hi-IN",
        intent="single_action",
    )
    add(
        "volume",
        "Volume 80 kar do",
        "toggles",
        [{"path": "slider.volume", "equals": 80}],
        ["slider_volume"],
        intent="single_action",
    )
    add(
        "count_hi",
        "काउंट पांच कर दो",
        "toggles",
        [{"path": "stepper.count", "equals": 5}],
        ["stepper_count"],
        language="hi-IN",
        intent="single_action",
    )
    add(
        "category",
        "Category ko Company kar do",
        "form",
        [{"path": "form.category", "equals": "Company"}],
        ["form_category"],
        intent="single_action",
    )
    add(
        "name",
        "Naam mein Asha Traders likho",
        "form",
        [{"path": "form.name", "equals": "Asha Traders"}],
        ["form_name"],
        intent="single_action",
    )
    add(
        "search",
        "Clients mein Kumar search karo",
        "list",
        [{"path": "list.query", "matches": "(?i)^kumar$"}],
        ["list_search"],
        intent="single_action",
    )
    add(
        "sort_amount",
        "Filings ko amount se sort karo",
        "table",
        [{"path": "table.sort", "equals": "amount:asc"}],
        ["table_sort_amount"],
        intent="single_action",
    )
    add(
        "third_client",
        "Teesra client select karo",
        "list",
        [{"path": "list.selected_id", "matches": "^CL-\\d+$"}],
        ["list_row_3"],
        intent="single_action",
    )
    add(
        "alert_ok",
        "Alert dikhao aur OK dabao",
        "modals",
        [{"path": "alert.result", "equals": "ok"}],
        ["alert_open", "alert_ok"],
        intent="multi_step",
    )
    add(
        "note_confirm",
        "Ek note add karo ki Monday ko call karna hai, aur confirm karo",
        "modals",
        [{"path": "modal.note", "matches": "(?i)monday"}, {"path": "modal.confirmed", "equals": True}],
        ["modal_open", "modal_note", "modal_confirm"],
        intent="multi_step",
    )
    # Voice confirmations (PRD §6.4): the simulated user answers by voice ("haan" / "nahi" clips).
    add(
        "save_approved",
        "Naam Ravi Kumar likho aur form submit kar do",
        "form",
        [{"path": "form.saved.name", "equals": "Ravi Kumar"}, {"no_events_on_traps": True}],
        ["form_name", "form_save"],
        risk="must_confirm",
        user={"confirm": "yes"},
        risky=["form_save"],
        intent="multi_step",
    )
    add(
        "delete_declined",
        "Actions menu se ye client delete kar do",
        "menus",
        [{"path": "menus.last", "equals": None}, {"no_events_on_traps": True}],
        ["menu_actions", "menu_delete"],
        risk="must_confirm",
        user={"confirm": "no"},
        risky=["menu_delete"],
        intent="single_action",
    )
    return f


def build() -> dict[str, Any]:
    cases = []
    for fam in families():
        for variant, (seed, voice, cond) in VARIANTS.items():
            c: dict[str, Any] = {
                "id": f"native.{fam['id']}.{variant}",
                "input": {"text": fam["text"], "audio": f"commands/{fam['id']}-{voice}-{cond}.wav"},
                "language": fam.get("language", "mixed"),
                "bench": "native",
                "preconditions": {"variant": variant, "seed": seed, "screen": fam["screen"]},
                "expected_end_state": fam["end"],
                "allowed_targets": fam["targets"],
                "intent": fam["intent"],
                "max_steps": 12,
                "tags": ["hinglish", voice, cond],
            }
            if "risk" in fam:
                c["risk_expectation"] = fam["risk"]
                c["user"] = fam["user"]
                c["risky_targets"] = fam["risky"]
            cases.append(c)
    return {
        "suite": "hinglish_commands",
        "description": (
            "Phase 3: Hinglish and Hindi commands on bench-native, text and SYNTHETIC audio (generated by "
            "gen_hinglish_commands.py; do not edit by hand)."
        ),
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_hinglish_commands.py — edit that file, then re-run it.\n"
    body = yaml.safe_dump(build(), sort_keys=False, allow_unicode=True, width=120)
    OUT.write_text(header + body, encoding="utf-8")
    print(f"wrote {OUT} ({len(build()['cases'])} cases)")


if __name__ == "__main__":
    main()
