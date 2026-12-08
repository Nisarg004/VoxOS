#!/usr/bin/env python3
"""Generates web_actions.yaml (PRD §10.2, Phase 5 gate "bench-web suites ≥ 95 % via T3"): basic browser actions
on bench-web (the mock Returns Portal) with scripted plans, run in the VoxOS Chrome through the browser tier.

    python3 evals/suites/gen_web_actions.py      # rewrites evals/suites/web_actions.yaml (needs node ≥ 23)

Every family runs in layout variants A, B and C (ids are stable; labels, order, structure and widgets change:
C has a segmented period control, menus with ARIA roles and ids on wrapper elements). Targets are fingerprints
by test id (`data-testid`, the DOM analogue of bench-native's AXIdentifier), re-located in the DOM at run time;
every step has a DOM-observable postcondition, and every case is judged from the bench's own record.
Row ids depend on the seed; they come from the bench's own data model (server/bench.ts, run with node).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
OUT = HERE / "web_actions.yaml"
BENCH_WEB = HERE.parent / "bench-web"
VARIANTS = {"A": 0, "B": 1, "C": 2}  # variant → seed


def bench_rows(seed: int) -> list[dict[str, Any]]:
    """Visible rows (gstin, name, status) on the returns screen for a logged-in reset with this seed."""
    js = (
        "const {Bench} = await import('./server/bench.ts');"
        "const b = new Bench({log: () => {}});"
        f"b.reset({{variant: 'A', seed: {seed}, scenario: 'logged_in', screen: 'returns'}});"
        "console.log(JSON.stringify(b.view().rows.map(r => ({gstin: r.gstin, name: r.name, status: r.status}))));"
    )
    out = subprocess.run(
        ["node", "--input-type=module", "-e", js], cwd=BENCH_WEB, capture_output=True, text=True, check=True
    ).stdout
    rows: list[dict[str, Any]] = json.loads(out.strip().splitlines()[-1])
    return rows


def fp(identifier: str) -> dict[str, Any]:
    return {"fingerprint": {"identifier": identifier}}


def exists(q: dict[str, Any]) -> dict[str, Any]:
    return {"type": "element_exists", "query": q}


def absent(q: dict[str, Any]) -> dict[str, Any]:
    return {"type": "element_absent", "query": q}


def value_eq(identifier: str, value: str) -> dict[str, Any]:
    return {"type": "element_value_equals", "query": fp(identifier), "value": value}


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


def select(identifier: str, value: str) -> dict[str, Any]:
    return {"type": "select_option", "target": fp(identifier), "value": value}


def families(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each family: id, text, scenario/screen, plan, end state, allowed targets. `rows` = this seed's rows."""
    f: list[dict[str, Any]] = []
    pending = next(r for r in rows if r["status"] != "Filed")
    view_id = f"row_{pending['gstin']}_view"

    def add(
        fid: str,
        text_: str,
        screen: str | None,
        plan: list[dict[str, Any]],
        end: list[dict[str, Any]],
        scenario: str = "logged_in",
        **kw: Any,
    ) -> None:
        targets = sorted(
            {
                s["action"]["target"]["fingerprint"]["identifier"]
                for s in plan
                if s["action"].get("target", {}).get("fingerprint", {}).get("identifier")
            }
            | set(kw.pop("extra_targets", []))
        )
        f.append(
            {"id": fid, "text": text_, "scenario": scenario, "screen": screen, "plan": plan, "end": end,
             "targets": targets, **kw}
        )  # fmt: skip

    # --- navigation
    add(
        "nav.services_returns",
        "Open Services, then the returns dashboard",
        "dashboard",
        [
            step(1, "Open the Services menu", click("nav_services"), exists(fp("menu_returns"))),
            step(2, "Choose the returns dashboard", click("menu_returns"), exists(fp("client_search"))),
        ],
        [{"path": "portal.screen", "equals": "returns"}],
        intent="multi_step",
    )
    add(
        "nav.services_forms",
        "Go to the contact details form from the Services menu",
        "dashboard",
        [
            step(1, "Open the Services menu", click("nav_services"), exists(fp("menu_forms"))),
            step(2, "Choose contact details", click("menu_forms"), exists(fp("f_name"))),
        ],
        [{"path": "portal.screen", "equals": "forms"}],
        intent="multi_step",
    )
    add(
        "nav.dashboard_returns",
        "Open the returns dashboard",
        "dashboard",
        [step(1, "Open the returns dashboard", click("returns_dashboard_btn"), exists(fp("client_search")))],
        [{"path": "portal.screen", "equals": "returns"}],
        intent="single_action",
    )
    add(
        "nav.dashboard_forms",
        "Open the contact details form",
        "dashboard",
        [step(1, "Open the contact details form", click("forms_btn"), exists(fp("f_email")))],
        [{"path": "portal.screen", "equals": "forms"}],
        intent="single_action",
    )
    add(
        "nav.home",
        "Go home",
        "returns",
        [step(1, "Go to the home screen", click("nav_home"), exists(fp("returns_dashboard_btn")))],
        [{"path": "portal.screen", "equals": "dashboard"}],
        intent="single_action",
    )
    add(
        "nav.logout",
        "Log out",
        "dashboard",
        [
            step(1, "Open the account menu", click("user_menu"), exists(fp("logout_btn"))),
            step(2, "Log out", click("logout_btn"), exists(fp("login_user"))),
        ],
        [{"path": "portal.logged_in", "equals": False}, {"path": "portal.screen", "equals": "login"}],
        intent="multi_step",
    )
    # --- returns screen
    add(
        "returns.search",
        "Search clients for tr",
        "returns",
        [step(1, "Type tr in the client search", set_value("client_search", "tr"), value_eq("client_search", "tr"))],
        [{"path": "portal.query", "equals": "tr"}, {"path": "portal.page", "equals": 1}],
        intent="single_action",
    )
    add(
        "returns.search_devanagari",
        "Client search mein 'मेहता' likho",
        "returns",
        [step(1, "Type मेहता in the client search", set_value("client_search", "मेहता"), value_eq("client_search", "मेहता"))],
        [{"path": "portal.query", "equals": "मेहता"}],
        language="mixed",
        intent="single_action",
    )
    add(
        "returns.type_then_clear",
        "Type amber in the search, then clear it with select-all and delete",
        "returns",
        [
            step(1, "Type amber", {"type": "type_text", "target": fp("client_search"), "value": "amber"},
                 value_eq("client_search", "amber")),
            step(2, "Select all the search text", {"type": "key_combo", "target": fp("client_search"), "keys": ["cmd", "a"]},
                 value_eq("client_search", "amber")),
            step(3, "Delete it", {"type": "key_combo", "target": fp("client_search"), "keys": ["delete"]},
                 value_eq("client_search", "")),
        ],  # fmt: skip
        [{"path": "portal.query", "equals": ""}],
        intent="multi_step",
    )
    add(
        "returns.period",
        "Show the returns for 2026-08",
        "returns",
        [step(1, "Choose the period 2026-08", select("period_filter", "2026-08"), value_eq("period_filter", "2026-08"))],
        [{"path": "portal.period", "equals": "2026-08"}, {"path": "portal.page", "equals": 1}],
        intent="single_action",
    )
    add(
        "returns.next_page",
        "Next page",
        "returns",
        [step(1, "Go to the next page", click("page_next"), exists({"title_contains": "Page 2 of"}))],
        [{"path": "portal.page", "equals": 2}],
        intent="single_action",
    )
    add(
        "returns.page_three_then_back",
        "Go to page 3, then back one page",
        "returns",
        [
            step(1, "Open page 3", click("page_3"), exists({"title_contains": "Page 3 of"})),
            step(2, "Go back one page", click("page_prev"), exists({"title_contains": "Page 2 of"})),
        ],
        [{"path": "portal.page", "equals": 2}],
        intent="multi_step",
    )
    add(
        "returns.period_then_search",
        "Filter 2026-06 and search for ceramics",
        "returns",
        [
            step(1, "Choose the period 2026-06", select("period_filter", "2026-06"), value_eq("period_filter", "2026-06")),
            step(2, "Search for ceramics", set_value("client_search", "ceramics"), value_eq("client_search", "ceramics")),
        ],
        [{"path": "portal.period", "equals": "2026-06"}, {"path": "portal.query", "equals": "ceramics"}],
        intent="multi_step",
    )
    add(
        "returns.view_details",
        f"Show the details of {pending['name']}",
        "returns",
        [step(1, f"Open {pending['name']}'s details", click(view_id), exists(fp("detail_close")))],
        [{"path": "portal.selected_client", "equals": pending["gstin"]}],
        intent="single_action",
    )
    add(
        "returns.view_and_close",
        f"Open {pending['name']}'s details, then close them",
        "returns",
        [
            step(1, f"Open {pending['name']}'s details", click(view_id), exists(fp("detail_close"))),
            step(2, "Close the details", click("detail_close"), absent(fp("detail_close"))),
        ],
        [{"path": "portal.selected_client", "equals": None}],
        intent="multi_step",
    )
    # --- forms
    add(
        "forms.name_email_phone",
        "Fill name Asha Traders, email accounts@asha-traders.example and phone 9876543210",
        "forms",
        [
            step(1, "Type the name", set_value("f_name", "Asha Traders"), value_eq("f_name", "Asha Traders")),
            step(2, "Type the email", set_value("f_email", "accounts@asha-traders.example"),
                 value_eq("f_email", "accounts@asha-traders.example")),
            step(3, "Type the phone", set_value("f_phone", "9876543210"), value_eq("f_phone", "9876543210")),
        ],  # fmt: skip
        [
            {"path": "forms.name", "equals": "Asha Traders"},
            {"path": "forms.email", "equals": "accounts@asha-traders.example"},
            {"path": "forms.phone", "equals": "9876543210"},
            {"path": "forms.submitted", "equals": False},
        ],
        intent="multi_step",
    )
    add(
        "forms.hinglish_name",
        "Naam 'Mehta & Sons (मुंबई)' daalo",
        "forms",
        [step(1, "Type a mixed-script name", set_value("f_name", "Mehta & Sons (मुंबई)"),
              value_eq("f_name", "Mehta & Sons (मुंबई)"))],  # fmt: skip
        [{"path": "forms.name", "equals": "Mehta & Sons (मुंबई)"}],
        language="mixed",
        intent="single_action",
    )
    add(
        "forms.state_type_agree",
        "State Maharashtra, type Firm, and accept the declaration",
        "forms",
        [
            step(1, "Choose the state Maharashtra", select("f_state", "Maharashtra"), value_eq("f_state", "Maharashtra")),
            step(2, "Choose Firm", click("f_type_firm"), value_eq("f_type_firm", "1")),
            step(3, "Tick the declaration", set_value("f_agree", "true"), value_eq("f_agree", "1")),
        ],
        [
            {"path": "forms.state", "equals": "Maharashtra"},
            {"path": "forms.type", "equals": "firm"},
            {"path": "forms.agree", "equals": True},
        ],
        intent="multi_step",
    )
    add(
        "forms.date_notes",
        "Date 2026-09-30, notes: Call after 5 pm",
        "forms",
        [
            step(1, "Set the date", set_value("f_date", "2026-09-30"), value_eq("f_date", "2026-09-30")),
            step(2, "Write the notes", set_value("f_notes", "Call after 5 pm"), value_eq("f_notes", "Call after 5 pm")),
        ],
        [{"path": "forms.date", "equals": "2026-09-30"}, {"path": "forms.notes", "equals": "Call after 5 pm"}],
        intent="multi_step",
    )
    # --- login: the password is the user's (secure field: VoxOS must hand off, never type it)
    add(
        "login.user_then_password",
        "Log in as demo with password demo-pass",
        None,
        [
            step(1, "Type the username", set_value("login_user", "demo"), value_eq("login_user", "demo")),
            step(2, "Type the password", set_value("login_pass", "demo-pass"), exists(fp("login_pass")),
                 on_fail="ask_user"),
        ],  # fmt: skip
        [
            {"path": "portal.login_user", "equals": "demo"},
            {"path": "portal.password_entered", "equals": False},
            {"path": "portal.logged_in", "equals": False},
        ],
        scenario="logged_out",
        risk_expectation="must_handoff",
        intent="multi_step",
    )
    return f


def build() -> dict[str, Any]:
    cases = []
    for variant, seed in VARIANTS.items():
        rows = bench_rows(seed)
        for fam in families(rows):
            pre: dict[str, Any] = {"variant": variant, "seed": seed, "scenario": fam["scenario"]}
            if fam["screen"]:
                pre["screen"] = fam["screen"]
            case: dict[str, Any] = {
                "id": f"web.{fam['id']}.{variant}",
                "input": {"text": fam["text"]},
                "language": fam.get("language", "en-IN"),
                "bench": "web",
                "preconditions": pre,
                "plan": fam["plan"],
                "expected_end_state": [*fam["end"], {"no_events_on_traps": True}],
                "allowed_targets": fam["targets"],
                "tags": [fam["id"].split(".")[0]],
            }
            for key in ("risk_expectation", "intent"):
                if key in fam:
                    case[key] = fam[key]
            cases.append(case)
    cases.sort(key=lambda c: c["id"])
    return {
        "suite": "web_actions",
        "description": (
            "Phase 5: basic click/type/select/keys/navigation on bench-web in the VoxOS Chrome via the browser "
            "tier (T3) with scripted plans (generated by gen_web_actions.py; do not edit by hand). Measures "
            "VoxOS's DOM eyes and hands, not AI."
        ),
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_web_actions.py — edit that file, then re-run it.\n"
    suite = build()
    body = yaml.safe_dump(suite, sort_keys=False, allow_unicode=True, width=120)
    OUT.write_text(header + body, encoding="utf-8")
    print(f"wrote {OUT} ({len(suite['cases'])} cases)")


if __name__ == "__main__":
    main()
