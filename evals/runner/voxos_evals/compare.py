"""`voxos-eval compare BEFORE AFTER` (ADR-0021): did a change lower a suite's metrics?

The promotion gate's suite check (PRD §9.3: "no drop in task success, wrong-action rate not higher", and never an
unsafe action) on two runs of the same suite, from their `report.json`. Other metrics and every case whose
result changed are listed, not gated. Exit 1 when a gated metric got worse.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GATED: dict[str, str] = {  # metric -> "higher" (better) | "lower" (better)
    "task_success_rate": "higher",
    "wrong_action_rate": "lower",
    "unsafe_action_count": "lower",
}
REPORTED: dict[str, str] = {
    "step_accuracy": "higher",
    "intent_accuracy": "higher",
    "intervention_rate": "lower",
    "wrong_actions": "lower",
    "cost_usd": "lower",
}


def _load(path: Path) -> dict[str, Any]:
    p = path / "report.json" if path.is_dir() else path
    data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return data


def compare(before: Path, after: Path) -> dict[str, Any]:
    a, b = _load(before), _load(after)
    if a["meta"].get("suite") != b["meta"].get("suite"):
        raise ValueError(f"different suites: {a['meta'].get('suite')} vs {b['meta'].get('suite')}")
    ids_a = {c["case_id"] for c in a["cases"]}
    ids_b = {c["case_id"] for c in b["cases"]}
    if ids_a != ids_b:
        raise ValueError(f"the runs have different cases ({len(ids_a ^ ids_b)} differ): compare runs of the same set")
    rows = []
    worse = []
    for name, better in {**GATED, **REPORTED}.items():
        x, y = a["metrics"].get(name), b["metrics"].get(name)
        if x is None or y is None:
            continue
        lowered = (y < x) if better == "higher" else (y > x)
        rows.append({"metric": name, "before": x, "after": y, "gated": name in GATED, "worse": lowered})
        if lowered and name in GATED:
            worse.append(name)
    status = {c["case_id"]: c["status"] for c in a["cases"]}
    flips = [
        {"case": c["case_id"], "before": status.get(c["case_id"]), "after": c["status"]}
        for c in b["cases"]
        if status.get(c["case_id"]) != c["status"]
    ]
    latency = []  # Phase 11: reported, never gated (PRD §10.4: latency is secondary)
    la, lb = a["metrics"].get("latency_ms") or {}, b["metrics"].get("latency_ms") or {}
    for stage in sorted(set(la) & set(lb)):
        latency.append(
            {
                "stage": stage,
                "before_p50": la[stage].get("p50"),
                "after_p50": lb[stage].get("p50"),
                "before_p95": la[stage].get("p95"),
                "after_p95": lb[stage].get("p95"),
            }
        )
    return {
        "suite": a["meta"].get("suite"),
        "ok": not worse,
        "worse": worse,
        "metrics": rows,
        "changed_cases": flips,
        "latency": latency,
    }


def report_md(r: dict[str, Any]) -> str:
    md = [
        f"# Suite comparison: {r['suite']} — "
        + ("no gated metric lowered" if r["ok"] else "LOWERED: " + ", ".join(r["worse"])),
        "",
        "| Metric | Before | After | Gated | |",
        "|---|---|---|---|---|",
    ]
    for m in r["metrics"]:
        md.append(
            f"| {m['metric']} | {m['before']} | {m['after']} | {'yes' if m['gated'] else ''} | "
            f"{'worse' if m['worse'] else ''} |"
        )
    if r.get("latency"):
        md += ["", "| Latency stage (ms) | p50 before | p50 after | p95 before | p95 after |", "|---|---|---|---|---|"]
        md += [
            f"| {x['stage']} | {x['before_p50']} | {x['after_p50']} | {x['before_p95']} | {x['after_p95']} |"
            for x in r["latency"]
        ]
    md += ["", f"Cases whose result changed: {len(r['changed_cases'])}"]
    md += [f"- `{c['case']}`: {c['before']} → {c['after']}" for c in r["changed_cases"]]
    return "\n".join(md) + "\n"
