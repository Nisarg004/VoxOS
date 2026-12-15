#!/usr/bin/env python3
"""Generates multi_step_known.yaml (speed plan S23, ADR-0026): commands across known apps through app adapters.

    python3 evals/suites/gen_multi_step_known.py      # rewrites evals/suites/multi_step_known.yaml

SPEED_PLAN §5 `multi_step_known` (gate ≥ 95 %): 2–5 step commands across known apps, the Notes example first
("Open Notes, write ABC, I have a lecture tomorrow, save it": class B, T_done p50 ≤ 1.0 s with Notes running), plus
the single-op adapter commands that are their building blocks (reminders, calendar, folders, search; tagged
`class:A-adapter`, reported apart). English, Hinglish, Devanagari. Judged by the real-app checker from the apps
themselves (Notes / Reminders / Calendar / TextEdit through their scripting dictionaries, Finder's front window,
the browser's last tab). Test data starts with "VoxOS test" and is deleted by the checker. Agent executor;
T_done = the `total` stage. No planner call is expected.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("multi_step_known.yaml")
T = "VoxOS test"


def build() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    def add(cid: str, text: str, lang: str, pre: dict[str, Any], end: list[dict[str, Any]], *tags: str) -> None:
        cases.append(
            {
                "id": f"msk.{cid}",
                "input": {"text": text},
                "language": lang,
                "bench": "real",
                "preconditions": pre,
                "expected_end_state": end,
                "intent": "multi_step" if "class:B" in tags else "single_action",
                "max_steps": 5,
                "tags": ["multi_step_known", "tier:t0", *tags],
            }
        )

    # --- The Notes example (class B) -------------------------------------------------------------------------------
    notes_running = {"app": "notes", "app_state": "window", "start_in": "finder", "start_state": "window"}
    notes_cold = {"app": "notes", "app_state": "quit", "start_in": "finder", "start_state": "window"}

    def note(title: str, *body: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [
            {"path": "notes_items.count", "equals": 1},
            {"path": "notes_items.first_name", "equals": title},
            {"path": "notes.frontmost", "equals": True},
        ]
        out += [{"path": "notes_items.first_body", "contains": b} for b in body]
        return out

    add("notes.example_en", f"Open Notes, write {T} ABC, I have a lecture tomorrow, save it", "en-IN",
        notes_running, note(f"{T} ABC", "I have a lecture tomorrow"), "class:B", "notes_example", "running")
    add("notes.example_hi", f"Notes kholo, {T} ABC likho, kal lecture hai, save karo", "mixed",
        notes_running, note(f"{T} ABC", "kal lecture hai"), "class:B", "notes_example", "running")
    add("notes.example_and", f"open notes and write {T} call mom, before 8 and save it", "en-IN",
        notes_running, note(f"{T} call mom", "before 8"), "class:B", "notes_example", "running")
    add("notes.example_dev", f"नोट्स खोलो, {T} दूध लेना लिखो, सेव करो", "hi-IN",
        notes_running, note(f"{T} दूध लेना", f"{T} दूध लेना"), "class:B", "notes_example", "running")
    add("notes.mein", f"Notes mein likho {T} groceries, milk and eggs", "mixed",
        notes_running, note(f"{T} groceries", "milk and eggs"), "class:B", "running")
    add("notes.write_in", f"write {T} project ideas in Notes", "en-IN",
        notes_running, note(f"{T} project ideas", f"{T} project ideas"), "class:B", "running")
    add("notes.example_cold", f"Open Notes, write {T} ABC, I have a lecture tomorrow, save it", "en-IN",
        notes_cold, note(f"{T} ABC", "I have a lecture tomorrow"), "class:B", "notes_example", "cold")
    add("notes.cold_hi", f"Notes kholo, {T} meeting notes likho, agenda pehle bhejo, save karo", "mixed",
        notes_cold, note(f"{T} meeting notes", "agenda pehle bhejo"), "class:B", "cold")

    # --- TextEdit (class B: open + type; type in the app in front) -------------------------------------------------
    finder_front = {"app": "finder", "checks": ["textedit"]}
    add("textedit.mein", f"TextEdit mein likho {T} meeting at 5", "mixed", finder_front,
        [{"path": "textedit.text", "equals": f"{T} meeting at 5"}, {"path": "textedit.frontmost", "equals": True}],
        "class:B")
    add("textedit.write_in", f"write {T} hello from VoxOS in TextEdit", "en-IN", finder_front,
        [{"path": "textedit.text", "equals": f"{T} hello from VoxOS"}, {"path": "textedit.frontmost", "equals": True}],
        "class:B")
    te_front = {"app": "textedit"}
    add("textedit.type", f"type {T} hello world", "en-IN", te_front,
        [{"path": "textedit.text", "equals": f"{T} hello world"}], "class:A-adapter")
    add("textedit.type_hi", f"{T} kal chhutti hai likho", "mixed", te_front,
        [{"path": "textedit.text", "equals": f"{T} kal chhutti hai"}], "class:A-adapter")

    # --- Reminders (EventKit) -------------------------------------------------------------------------------------
    rem = {"app": "reminders"}
    add("reminders.en", f"Remind me to {T} call Ravi tomorrow at 6 pm", "en-IN", rem,
        [{"path": "reminders.count", "equals": 1}, {"path": "reminders.first_name", "equals": f"{T} call Ravi"},
         {"path": "reminders.first_due_rel", "equals": "+1d 18:00"}], "class:A-adapter")
    add("reminders.hi", f"kal subah 9 baje {T} dawai lena yaad dilana", "mixed", rem,
        [{"path": "reminders.count", "equals": 1}, {"path": "reminders.first_name", "equals": f"{T} dawai lena"},
         {"path": "reminders.first_due_rel", "equals": "+1d 09:00"}], "class:A-adapter")
    add("reminders.no_time", f"add a reminder to {T} buy milk", "en-IN", rem,
        [{"path": "reminders.count", "equals": 1}, {"path": "reminders.first_name", "equals": f"{T} buy milk"},
         {"path": "reminders.first_due_rel", "equals": None}], "class:A-adapter")

    # --- Calendar (EventKit) --------------------------------------------------------------------------------------
    cal = {"app": "finder", "checks": ["calendar"]}
    add("calendar.hi", f"kal 10 baje {T} meeting add karo calendar mein", "mixed", cal,
        [{"path": "calendar.count", "equals": 1}, {"path": "calendar.first_title", "equals": f"{T} meeting"},
         {"path": "calendar.first_start_rel", "equals": "+1d 10:00"}, {"path": "calendar.first_minutes", "equals": 60}],
        "class:A-adapter")
    add("calendar.en", f"schedule a {T} call with Asha tomorrow at 4 pm", "en-IN", cal,
        [{"path": "calendar.count", "equals": 1}, {"path": "calendar.first_title", "equals": f"{T} call with Asha"},
         {"path": "calendar.first_start_rel", "equals": "+1d 16:00"}], "class:A-adapter")

    # --- Finder folders -------------------------------------------------------------------------------------------
    fin = {"app": "finder", "checks": ["finder"]}
    add("folder.downloads", "open downloads folder", "en-IN", fin,
        [{"path": "finder.front_path", "equals": "~/Downloads"}, {"path": "finder.frontmost", "equals": True}],
        "class:A-adapter")
    add("folder.documents_hi", "documents folder kholo", "mixed", fin,
        [{"path": "finder.front_path", "equals": "~/Documents"}], "class:A-adapter")

    # --- Search in a browser --------------------------------------------------------------------------------------
    ch = {"app": "chrome", "checks": ["chrome"]}
    add("search.chrome", "search google for weather in pune", "en-IN", ch,
        # A browser loads an opened URL into a blank New Tab when that is the active tab (Chrome and Safari): the
        # proof is the last tab's URL changing to the search (recorded before the case), not a tab count.
        [{"path": "chrome.url_changed", "equals": True}, {"path": "chrome.new_page", "equals": True},
         {"path": "chrome.last_url", "contains": "google.com/search?q=weather"}], "class:A-adapter")
    sa = {"app": "safari", "checks": ["safari"]}
    add("search.safari_hi", "weather in pune google karo", "mixed", sa,
        # Safari loads an opened URL into its blank tab when there is one (no tab added): the page is what counts.
        # The checker closes earlier test search tabs and records the last tab's URL first: it must change.
        [{"path": "safari.url_changed", "equals": True}, {"path": "safari.new_page", "equals": True},
         {"path": "safari.last_url", "contains": "google.com/search?q=weather"},
         {"path": "safari.frontmost", "equals": True}], "class:A-adapter")
    add("search.youtube_hi", "youtube pe lofi music search karo", "mixed", ch,
        [{"path": "chrome.url_changed", "equals": True}, {"path": "chrome.new_page", "equals": True},
         {"path": "chrome.last_url", "contains": "youtube.com/results?search_query=lofi"}], "class:A-adapter")

    return {
        "suite": "multi_step_known",
        "description": "Speed plan S23: commands across known apps through app adapters (gen_multi_step_known.py).",
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_multi_step_known.py — edit that file, then re-run it.\n"
    data = build()
    OUT.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    print(f"wrote {OUT} ({len(data['cases'])} cases)")


if __name__ == "__main__":
    main()
