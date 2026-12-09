"""Tier audit (PRD §4.3, Phase 5 gate "escalation never skips a tier"): from a step's tier record, check
that it started on the lowest tier that applies and only moved up one applicable tier at a time, each after
the lower one failed.

The ladder per app: T0 (open/scripts) for app-level actions; T2 (Accessibility) for native apps, or T3 (DOM)
for the VoxOS Chrome; then T4 (vision). T1 (skill replay, ADR-0016) escalates to T2 only by self-healing
(ADR-0017: the element is re-located on the Accessibility tree). A browser step never uses T2 (the DOM
replaces it); a native step has no T3. So "next tier" means the next one in the step's own ladder.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

LADDERS = {"T0": ["T0"], "T1": ["T1", "T2"], "T2": ["T2", "T4"], "T3": ["T3", "T4"]}
SUCCESS = {"verified", "handoff", "cancelled"}


def audit(tiers: Sequence[dict[str, Any]]) -> list[str]:
    """Violations in one step's tier record (empty = fine)."""
    if not tiers:
        return []
    first = str(tiers[0]["tier"])
    if first == "T4":
        return ["started on T4: vision is never the first tier"]
    ladder = LADDERS.get(first)
    if ladder is None:
        return [f"unknown first tier {first}"]
    out: list[str] = []
    for i, t in enumerate(tiers):
        tier = str(t["tier"])
        if i >= len(ladder) or tier != ladder[i]:
            out.append(f"tier {i + 1} is {tier}, expected {ladder[i] if i < len(ladder) else 'none'}")
            break
        if i + 1 < len(tiers) and str(t.get("result")) in SUCCESS:
            out.append(f"escalated past {tier} although it ended {t.get('result')}")
        if int(t.get("attempts", 1)) > 3:
            out.append(f"{tier}: {t.get('attempts')} attempts (max 1 + 2 retries)")
    return out
