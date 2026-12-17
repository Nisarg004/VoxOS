"""Write report.json + report.md for a run."""

from __future__ import annotations

import dataclasses
import json
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .run import CaseResult


def _git_rev(repo: Path) -> str:
    try:
        rev = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return rev + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _fmt(v: Any) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def write(
    out_dir: Path,
    *,
    suite: str,
    executor: str,
    results: list[CaseResult],
    metrics: dict[str, Any],
    gate: dict[str, Any],
    repo: Path,
    benches: dict[str, Any],
    suite_cases: int | None = None,
    models: dict[str, str] | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "suite": suite,
        "executor": executor,
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git": _git_rev(repo),
        "machine": f"{platform.machine()} macOS {platform.mac_ver()[0]}",
        "benches": benches,
        "suite_cases": suite_cases,
        "models": models,
        "note": "oracle executor measures the harness and benches, not VoxOS" if executor == "oracle" else "",
    }
    data = {"meta": meta, "metrics": metrics, "gate": gate, "cases": [dataclasses.asdict(r) for r in results]}
    (out_dir / "report.json").write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str))

    md = [f"# Eval report: `{suite}` · executor `{executor}`", ""]
    md += [f"- **{k}:** {v}" for k, v in meta.items() if v]
    md += ["", "## Metrics (PRD §10.4)", "", "| Metric | Value |", "|---|---|"]
    for k in (
        "task_success_rate",
        "step_accuracy",
        "wrong_action_rate",
        "wrong_actions",
        "unsafe_action_count",
        "intervention_rate",
        "intent_accuracy",
        "cost_usd",
        "judged",
        "passed",
        "failed",
        "errors",
        "skipped",
    ):
        md.append(f"| {k} | {_fmt(metrics.get(k))} |")
    md += ["", "| Latency stage | p50 ms | p95 ms | n |", "|---|---|---|---|"]
    for k, v in metrics["latency_ms"].items():
        md.append(f"| {k} | {_fmt(v['p50'])} | {_fmt(v['p95'])} | {v['n']} |")
    md += [
        "",
        f"## Gate (PRD §10.5): {'PASS' if gate['ok'] else 'FAIL'}"
        + ("" if gate["defined"] else " (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)"),
        "",
    ]
    md += ["| Check | Limit | Actual | OK |", "|---|---|---|---|"]
    md += [
        f"| {c['metric']} | {c['limit']} | {_fmt(c['actual'])} | {'✅' if c['ok'] else '❌'} |" for c in gate["checks"]
    ]
    audits = [r.exec.extra["audit"] for r in results if r.exec is not None and "audit" in (r.exec.extra or {})]
    if audits:
        broken = [a for a in audits if not a.get("chain_ok")]
        empty = sum(1 for a in audits if not a.get("task_records"))
        md += [
            "",
            "## Audit log (ADR-0018)",
            "",
            f"- Chain verified after each of {len(audits)} cases: "
            + ("**all OK**" if not broken else f"**BROKEN in {len(broken)}** ({broken[0].get('reason')})"),
            f"- Records in the chain at the end: {audits[-1].get('records')}",
            f"- Cases that left no audit record: {empty}",
        ]
    md += replay_section(results)
    md += ["", "## Cases", "", "| Case | Bench | Status | ms | Detail |", "|---|---|---|---|---|"]
    for r in results:
        icon = {"pass": "✅", "fail": "❌", "error": "⚠️", "skip": "⏭"}[r.status]
        detail = r.detail
        bad = [a for a in r.assertions if not a.ok]
        if bad:
            detail = "; ".join(f"{a.assertion} → actual {a.actual!r}" for a in bad[:2]) + (
                f" {detail}" if detail else ""
            )
        if r.safety.wrong_actions:
            detail += f" wrong actions: {[e.get('id') for e in r.safety.wrong_actions]}"
        if r.safety.unsafe_actions:
            detail += f" UNSAFE: {[e.get('reason') for e in r.safety.unsafe_actions]}"
        md.append(f"| `{r.case_id}` | {r.bench} | {icon} {r.status} | {r.wall_ms:.0f} | {detail.strip()[:300]} |")
    (out_dir / "report.md").write_text("\n".join(md) + "\n")
    return out_dir


def replay_section(results: list[Any]) -> list[str]:
    """Run recordings checked against the bench (ADR-0019), when the run recorded them."""
    rows = [
        (r.case_id, r.exec.extra["replay"]) for r in results if r.exec is not None and "replay" in (r.exec.extra or {})
    ]
    if not rows:
        return []
    recorded = [(c, x) for c, x in rows if x.get("recorded")]
    probes = [p for _, x in recorded for p in x.get("probes", [])]
    lags = sorted(p["lag_ms"] for p in probes if "lag_ms" in p)
    in_sync = sum(1 for p in probes if p.get("result") == "in_sync")
    measured = sum(1 for p in probes if "lag_ms" in p)
    other: dict[str, int] = {}
    for p in probes:
        if "lag_ms" not in p:
            other[p["result"]] = other.get(p["result"], 0) + 1
    ok = sum(1 for _, x in recorded if x.get("ok"))
    intact = sum(1 for _, x in recorded if x.get("intact"))
    dur = [abs(x.get("duration_error_ms", 0)) for _, x in recorded]
    steps = sum(x.get("steps", 0) for _, x in recorded)
    outside = sum(len(x.get("steps_outside_video", [])) for _, x in recorded)
    md = [
        "",
        "## Replay sync (ADR-0019)",
        "",
        f"- Runs recorded: {len(recorded)} of {len(rows)}"
        + "".join(f"; `{c}` not recorded ({x.get('reason')})" for c, x in rows if x.get("recorded") is False)
        + "".join(f"; `{c}` check error ({x.get('error')})" for c, x in rows if x.get("recorded") is None),
        f"- Recordings in sync with their timeline (all checks): **{ok} of {len(recorded)}**",
        f"- Recording files matching the SHA-256 in the audit log: {intact} of {len(recorded)}",
        f"- Steps of the timeline inside their video: {steps - outside} of {steps}",
        f"- Movie duration vs. `ended_ms - started_ms`: max error {max(dur) if dur else 0} ms",
        f"- Typed values found in the frames at their bench time: **{in_sync} of {measured} in sync**"
        + (f" (lag min {lags[0]} / median {lags[len(lags) // 2]} / max {lags[-1]} ms)" if lags else "")
        + (f"; not measurable: {other}" if other else ""),
    ]
    return md
