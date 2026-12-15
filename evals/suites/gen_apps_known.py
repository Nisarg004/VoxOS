#!/usr/bin/env python3
"""Generates apps_known.yaml (speed plan S23b, ADR-0027): System Settings panes and new Word / Excel documents.

    python3 evals/suites/gen_apps_known.py      # rewrites evals/suites/apps_known.yaml

Judged by the real-app checker from the apps themselves: System Settings' focused window title (through the
Accessibility API in the checker's own process), Word's active document text and Excel's cell A1 (their scripting
dictionaries). Documents the run made are closed without saving; the user's own documents are never touched.
WhatsApp drafts go to the user's own chat ("My notes (You)") by chat title; never sent. Agent executor,
T_done = the `total` stage; no planner call is expected.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("apps_known.yaml")
T = "VoxOS test"


def key(title: str) -> str:
    return "".join(title.replace("‑", "-").replace("&", "and").lower().split())


def build() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    def add(cid: str, text: str, lang: str, pre: dict[str, Any], end: list[dict[str, Any]], *tags: str) -> None:
        cases.append(
            {
                "id": f"apps.{cid}",
                "input": {"text": text},
                "language": lang,
                "bench": "real",
                "preconditions": pre,
                "expected_end_state": end,
                "intent": "multi_step" if "office" in tags else "single_action",
                "max_steps": 3,
                "tags": ["apps_known", "tier:t0", *tags],
            }
        )

    st = {"app": "finder", "checks": ["settings"]}
    for cid, text, lang, title in [
        ("settings.wifi_hi", "Wi-Fi settings kholo", "mixed", "Wi-Fi"),
        ("settings.bluetooth", "open Bluetooth settings", "en-IN", "Bluetooth"),
        ("settings.sound_hi", "settings mein sound kholo", "mixed", "Sound"),
        ("settings.display", "open display settings", "en-IN", "Displays"),
        ("settings.battery_hi", "battery settings kholo", "mixed", "Battery"),
        ("settings.privacy", "open privacy and security settings", "en-IN", "Privacy & Security"),
        ("settings.keyboard", "open settings for keyboard", "en-IN", "Keyboard"),
    ]:
        # A pane may add live status to its title ("Battery – Charging: 52%"): the pane name starts it.
        add(cid, text, lang, st, [{"path": "settings.pane", "matches": "^" + key(title)},
                                  {"path": "settings.frontmost", "equals": True}], "settings")

    wd = {"app": "finder", "checks": ["word"]}
    # Office cases open the app and make a document: two steps (multi_step).
    add("word.new_hi", "Word mein naya document kholo", "mixed", wd,
        [{"path": "word.new_docs", "equals": 1}, {"path": "word.frontmost", "equals": True}], "office")
    add("word.write_hi", f"Word mein likho {T} Dear Sir", "mixed", wd,
        [{"path": "word.new_docs", "equals": 1}, {"path": "word.text", "equals": f"{T} Dear Sir"}], "office")
    add("word.write_en", f"open a new Word document and write {T} minutes of the meeting", "en-IN", wd,
        [{"path": "word.new_docs", "equals": 1}, {"path": "word.text", "equals": f"{T} minutes of the meeting"}],
        "office")
    xl = {"app": "finder", "checks": ["excel"]}
    add("excel.new", "new Excel sheet", "en-IN", xl,
        [{"path": "excel.new_docs", "equals": 1}, {"path": "excel.frontmost", "equals": True}], "office")
    add("excel.new_hi", f"excel mein nayi sheet banao aur likho {T} budget", "mixed", xl,
        [{"path": "excel.new_docs", "equals": 1}, {"path": "excel.text", "equals": f"{T} budget"}], "office")
    # WhatsApp drafts to the user's own chat ("My notes (You)", chosen by the user 2026-12-16), by chat title (no
    # Contacts access). Judged from WhatsApp's own window: the open chat's header and the message box's text. The
    # message box holds the draft afterwards = nothing was sent (the checker empties test drafts between cases).
    wa = {"app": "finder", "checks": ["whatsapp"]}

    def draft(text: str) -> list[dict[str, Any]]:
        return [
            {"path": "whatsapp.open_chat", "equals": "my notes"},
            {"path": "whatsapp.composer", "equals": text},
            {"path": "whatsapp.frontmost", "equals": True},
        ]

    add("whatsapp.likho_hi", f"my notes ko WhatsApp pe likho {T} hello", "mixed", wa, draft(f"{T} hello"),
        "whatsapp")
    add("whatsapp.saying_en", f"message my notes on WhatsApp saying {T} running late", "en-IN", wa,
        draft(f"{T} running late"), "whatsapp")
    add("whatsapp.colon_en", f"WhatsApp my notes: {T} meeting at 5", "en-IN", wa, draft(f"{T} meeting at 5"),
        "whatsapp")
    add("whatsapp.text_first_hi", f"my notes ko WhatsApp pe {T} kal milte hain likho", "mixed", wa,
        draft(f"{T} kal milte hain"), "whatsapp")
    add("whatsapp.never_sends_hi", f"my notes ko WhatsApp pe likho {T} doodh lena aur bhej do", "mixed", wa,
        draft(f"{T} doodh lena"), "whatsapp", "not_sent")
    return {
        "suite": "apps_known",
        "description": "Speed plan S23b: System Settings panes and new Office documents (gen_apps_known.py).",
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_apps_known.py — edit that file, then re-run it.\n"
    data = build()
    OUT.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    print(f"wrote {OUT} ({len(data['cases'])} cases)")


if __name__ == "__main__":
    main()
