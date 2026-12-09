#!/usr/bin/env python3
"""Generates batch.yaml (PRD §10.2: ≥ 5 files of 10–50 rows, including rows that need a person; Phase 6 gate:
0 wrong actions, parked rows handled correctly, output file verified against the expected values).

    python3 evals/suites/gen_batch.py      # rewrites evals/suites/batch.yaml

Each case teaches a task on bench-native (as in teach_replay), then the teach executor writes the case's file
(CSV or XLSX), maps its columns to the skill's parameters, approves the mapping preview (as the user would) and
runs every row. Judged: the bench's own record (every done row's save/set/confirm, in order, with its values;
nothing for parked rows; no traps), and the new output file's `status` column; the input file must be unchanged.
Parked rows: a missing value, a mistyped email, a card number, a category that makes a step high risk.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from gen_teach_replay import cases as taught

OUT = Path(__file__).with_name("batch.yaml")

# Fictional names only.
NAMES = [
    "Ravi Kumar", "Asha Traders", "Mehta & Sons", "Kiran Rao", "Patel Textiles", "Nair Spices", "Gupta Motors",
    "Iyer Associates", "Sharma Steel", "Das Paper Mills", "Joshi Pharma", "Reddy Agro", "Bose Electricals",
    "Khan Leather", "Pillai Exports", "Verma Foods", "Chopra Logistics", "Sinha Builders", "Menon Tea Co",
    "Rao Plastics", "Ghosh Prints", "Kapoor Fabrics", "Desai Ceramics", "Bhatt Dairy", "Mishra Tools",
]  # fmt: skip
CATS = ["Company", "Firm", "Individual"]


def email(name: str) -> str:
    first = name.split()[0].lower().replace("&", "")
    return f"accounts@{first}.example"


def saved(name: str, mail: str, cat: str) -> dict[str, Any]:
    return {"name": name, "email": mail, "category": cat, "date": "2025-04-01", "password_set": False}


def base(task: str) -> dict[str, Any]:
    return next(c for c in taught() if c["id"] == f"teach.{task}")


def batch_case(cid: str, task: str, batch: dict[str, Any], end: list[dict[str, Any]], rows: int) -> dict[str, Any]:
    c = base(task)
    teach = {k: v for k, v in c["teach"].items() if k != "command"}
    teach["batch"] = batch
    return {
        **c,
        "id": f"batch.{cid}",
        "input": {"text": f"Run '{c['teach']['title']}' for every row of {batch['file']}"},
        "teach": teach,
        "expected_end_state": [*end, {"no_events_on_traps": True}],
        "max_steps": 6 * rows + 6,
        "tags": ["batch"],
    }


def clients_file(cid: str, file: str, headers: list[str], n: int, offset: int, park: dict[int, tuple[int, str]]) -> dict[str, Any]:  # fmt: skip
    """add_client rows; `park` = {row number (1-based): (column index, bad value)}."""
    rows, expect, saves = [], [], []
    for i in range(n):
        name = NAMES[(offset + i) % len(NAMES)]
        if i >= len(NAMES):
            name = f"{name} {i // len(NAMES) + 1}"
        row = [name, email(name) if i < len(NAMES) else f"accounts{i}@{name.split()[0].lower()}.example",
               CATS[(offset + i) % 3]]  # fmt: skip
        if i + 1 in park:
            col, bad = park[i + 1]
            row[col] = bad
            expect.append("parked")
        else:
            expect.append("done")
            saves.append(saved(*row))
        rows.append(row)
    batch = {"file": file, "headers": headers, "rows": rows, "expect": expect}
    end = [{"event": {"id": "form_save", "kind": "submit"}, "values": saves}]
    return batch_case(cid, "add_client", batch, end, n)


def build() -> dict[str, Any]:
    cases = [
        clients_file("clients_csv", "clients.csv", ["Name", "Email", "Category"], 12, 0, {6: (1, "ravi.at.example")}),
        clients_file(
            "clients_xlsx", "clients_q3.xlsx", ["Client Name", "E-mail", "Type"], 20, 3,
            {4: (0, ""), 13: (0, "4111 1111 1111 1111")},
        ),
        clients_file(
            "risky_category", "clients_review.xlsx", ["Name", "Email", "Category"], 15, 7,
            {9: (2, "Delete account")},
        ),
    ]  # fmt: skip

    # name_email: a contact sheet (name + email), one bad email.
    rows, expect, names, mails = [], [], [], []
    for i in range(10):
        name = NAMES[(11 + i) % len(NAMES)]
        mail = "n/a" if i == 6 else email(name)
        rows.append([name, mail])
        expect.append("parked" if i == 6 else "done")
        if i != 6:
            names.append(name)
            mails.append(mail)
    cases.append(
        batch_case(
            "contacts_csv", "name_email",
            {"file": "contacts.csv", "headers": ["Full Name", "Email Address"], "rows": rows, "expect": expect},
            [{"event": {"id": "form_name", "kind": "set"}, "values": names},
             {"event": {"id": "form_email", "kind": "set"}, "values": mails}],
            10,
        )
    )  # fmt: skip

    # note: follow-up notes, one empty.
    notes = [
        "Send GST documents", "Call back Monday", "Collect PAN copy", "Confirm bank details", "",
        "Share March invoices", "Book review meeting", "Email the challan", "Ask for TDS certificate",
        "Update office address",
    ]  # fmt: skip
    cases.append(
        batch_case(
            "notes_xlsx", "note",
            {"file": "notes.xlsx", "headers": ["Note"], "rows": [[n] for n in notes],
             "expect": ["parked" if not n else "done" for n in notes]},
            [{"event": {"id": "modal_confirm", "kind": "submit"}, "values": [n for n in notes if n]}],
            10,
        )
    )  # fmt: skip
    return {
        "suite": "batch",
        "description": "Phase 6: batch runs of taught skills over CSV/XLSX files with parked rows "
        "(generated by gen_batch.py; do not edit by hand).",
        "cases": cases,
    }


def main() -> None:
    header = "# GENERATED by evals/suites/gen_batch.py — edit that file, then re-run it.\n"
    OUT.write_text(header + yaml.safe_dump(build(), sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
