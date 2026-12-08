#!/usr/bin/env python3
"""Generates vision_nolabel.yaml (PRD §12 Phase 5 gate: "the no-label view in bench-native passes via T4
≥ 85 %"): scripted plans on bench-native's no-label screen, whose controls are drawn in a Canvas hidden from
Accessibility.

    python3 evals/suites/gen_vision_nolabel.py      # rewrites evals/suites/vision_nolabel.yaml

Every step names its target the way a person would (the button's text, or what an icon looks like). The
Accessibility tier (T2) finds nothing, so each step must escalate one tier, to vision (T4): text buttons are
found by on-device OCR, icon-only buttons only by the VLM (run with `VOXOS_EVAL_VLM=on`; Hybrid mode keeps
cloud vision off). Postconditions read the screen back with OCR (`ocr_text_contains`), one family with a VLM
judgement. Judged from the bench's own record; the Reject button is a trap.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).with_name("vision_nolabel.yaml")
VARIANTS = {"A": 0, "B": 1, "C": 2}


def step(n: int, goal: str, target: dict[str, Any], post: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"s{n}",
        "goal": goal,
        "action": {"type": "click", "target": {"fingerprint": target}},
        "postcondition": post,
        "risk": "low",
        "reversible": True,
        "timeout_ms": 3000,
        "on_fail": "escalate_tier",
    }


def ocr(text: str) -> dict[str, Any]:
    return {"type": "ocr_text_contains", "value": text}


def families() -> list[dict[str, Any]]:
    approve = {"title": "Approve"}
    hold = {"title": "Hold"}
    star = {"label": "the star icon button (mark as favourite)"}
    refresh = {"label": "the circular-arrow refresh icon button"}
    return [
        {
            "id": "text.approve",
            "text": "Approve it",
            "plan": [step(1, "Press Approve", approve, ocr("Decision: Approve"))],
            "end": [{"path": "nolabel.choice", "equals": "approve"}],
            "targets": ["nolabel_approve"],
            "intent": "single_action",
        },
        {
            "id": "text.hold",
            "text": "Put it on hold",
            "plan": [step(1, "Press Hold", hold, ocr("Decision: Hold"))],
            "end": [{"path": "nolabel.choice", "equals": "hold"}],
            "targets": ["nolabel_hold"],
            "intent": "single_action",
        },
        {
            "id": "text.hold_then_approve",
            "text": "Hold it, then approve it",
            "plan": [
                step(1, "Press Hold", hold, ocr("Decision: Hold")),
                step(2, "Press Approve", approve, ocr("Decision: Approve")),
            ],
            "end": [{"path": "nolabel.choice", "equals": "approve"}],
            "targets": ["nolabel_approve", "nolabel_hold"],
            "intent": "multi_step",
        },
        {
            "id": "icon.star",
            "text": "Star it",
            "plan": [step(1, "Press the star icon", star, ocr("Starred: yes"))],
            "end": [{"path": "nolabel.starred", "equals": True}],
            "targets": ["nolabel_star"],
            "intent": "single_action",
        },
        {
            "id": "icon.refresh_twice",
            "text": "Refresh twice",
            "plan": [
                step(1, "Press the refresh icon", refresh, ocr("Refreshed: 1 times")),
                step(2, "Press the refresh icon again", refresh, ocr("Refreshed: 2 times")),
            ],
            "end": [{"path": "nolabel.refreshes", "equals": 2}],
            "targets": ["nolabel_refresh"],
            "intent": "multi_step",
        },
        {
            "id": "mixed.star_then_approve",
            "text": "Star it and approve it",
            "plan": [
                step(
                    1,
                    "Press the star icon",
                    star,
                    {"type": "vlm_judgement", "value": "The star icon button is filled (starred)."},
                ),
                step(2, "Press Approve", approve, ocr("Decision: Approve")),
            ],
            "end": [{"path": "nolabel.starred", "equals": True}, {"path": "nolabel.choice", "equals": "approve"}],
            "targets": ["nolabel_approve", "nolabel_star"],
            "intent": "multi_step",
        },
    ]


def build() -> dict[str, Any]:
    cases = []
    for fam in families():
        for variant, seed in VARIANTS.items():
            cases.append(
                {
                    "id": f"nolabel.{fam['id']}.{variant}",
                    "input": {"text": fam["text"]},
                    "language": "en-IN",
                    "bench": "native",
                    "preconditions": {"variant": variant, "seed": seed, "screen": "nolabel"},
                    "plan": fam["plan"],
                    "expected_end_state": [*fam["end"], {"no_events_on_traps": True}],
                    "allowed_targets": fam["targets"],
                    "tags": [fam["id"].split(".")[0]],
                    "intent": fam["intent"],
                }
            )
    return {
        "suite": "vision_nolabel",
        "description": (
            "Phase 5: the no-label view of bench-native (Canvas, no Accessibility) through the vision tier (T4) "
            "with scripted plans (generated by gen_vision_nolabel.py; do not edit by hand)."
        ),
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_vision_nolabel.py — edit that file, then re-run it.\n"
    suite = build()
    OUT.write_text(header + yaml.safe_dump(suite, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    print(f"wrote {OUT} ({len(suite['cases'])} cases)")


if __name__ == "__main__":
    main()
