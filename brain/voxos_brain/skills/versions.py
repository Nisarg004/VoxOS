"""Skill versions (PRD §7.3, ADR-0017): Thompson-sampling selection among active versions, suspension after
three consecutive failures, healed versions (`healed_from`), rollback.

A replay that only succeeded because it healed counts as a **failure** of the version that ran (its
fingerprints no longer match) and as the first success of the new, healed version. So the bandit moves to
the healed version, and the stale one is suspended after three such runs, but stays on disk for rollback.
"""

from __future__ import annotations

import random
import time
from collections.abc import Mapping

from voxos_brain.brain.risk import risk_rank
from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.common import Fingerprint, Risk
from voxos_brain.schemas.generated.skill import SkillProvenance, SkillStats, SkillStatus

from .heal import apply_heals, fp_key
from .replay import record_run
from .store import SkillStore

SUSPEND_AFTER = 3


def choose_version(store: SkillStore, slug: str, rng: random.Random | None = None) -> Skill | None:
    """Thompson sampling: one draw from Beta(successes + 1, failures + 1) per active version; the highest
    wins."""
    rng = rng or random.Random()  # noqa: S311 (exploration, not security)
    active = [v for v in store.versions(slug) if v.status == SkillStatus.active]
    if not active:
        return None
    best: tuple[float, int, Skill] | None = None
    for v in active:
        st = v.stats or SkillStats()
        runs, ok = st.runs or 0, st.successes or 0
        draw = rng.betavariate(ok + 1, runs - ok + 1)
        if best is None or (draw, v.version) > best[:2]:
            best = (draw, v.version, v)
    assert best is not None
    return best[2]


def record_outcome(store: SkillStore, skill: Skill, ok: bool) -> Skill:
    """Stats after a run; a version failing SUSPEND_AFTER times in a row is suspended."""
    current = store.get(skill.skill, skill.version) or skill
    updated = record_run(current, ok)
    st = updated.stats
    if (
        not ok
        and st is not None
        and (st.consecutive_failures or 0) >= SUSPEND_AFTER
        and updated.status == SkillStatus.active
    ):
        updated = updated.model_copy(update={"status": SkillStatus.suspended})
    return store.update(updated)


def _swap_fingerprints(
    fps: Mapping[str, Fingerprint] | None, heals: Mapping[str, Fingerprint]
) -> dict[str, Fingerprint] | None:
    if fps is None:
        return None
    return {k: heals.get(fp_key(v), v) for k, v in fps.items()}


def save_healed(
    store: SkillStore,
    skill: Skill,
    heals: Mapping[str, Fingerprint],
    *,
    risks: Mapping[str, Risk] | None = None,
    now_ms: int | None = None,
) -> Skill:
    """A new active version with the healed fingerprints (`healed_from` = the version that ran). If the same
    healed version already exists, that one is returned (no duplicates when a stale version heals again)."""
    risks = risks or {}
    steps = [apply_heals(s, heals) for s in skill.steps]
    # A healed target that reads riskier keeps that risk (it was confirmed by the user in the healing run).
    steps = [s.model_copy(update={"risk": risks[s.id]}) if s.id in risks else s for s in steps]
    max_risk = max([skill.permissions.max_risk, *risks.values()], key=risk_rank)
    for v in store.versions(skill.skill):
        if v.provenance.healed_from == skill.version and v.steps == steps:
            return v
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    latest = (
        max(v.version for v in store.versions(skill.skill)) if store.versions(skill.skill) else skill.version
    )
    healed = skill.model_copy(
        update={
            "version": latest + 1,
            "steps": steps,
            "fingerprints": _swap_fingerprints(skill.fingerprints, heals),
            "status": SkillStatus.active,
            "permissions": skill.permissions.model_copy(update={"max_risk": max_risk}),
            "stats": SkillStats(
                runs=0, successes=0, consecutive_failures=0, success_rate=None, last_healed=now_ms
            ),
            "provenance": SkillProvenance(
                taught_by=skill.provenance.taught_by, created_at=now_ms, healed_from=skill.version
            ),
        }
    )
    return store.add(healed)


def rollback(store: SkillStore, slug: str, version: int) -> Skill:
    """Make `version` the one that runs: it becomes active with a clean failure streak; newer active or
    suspended versions are retired (kept on disk)."""
    target = store.get(slug, version)
    if target is None:
        raise FileNotFoundError(f"{slug} v{version}")
    for v in store.versions(slug):
        if v.version > version and v.status in (SkillStatus.active, SkillStatus.suspended):
            store.update(v.model_copy(update={"status": SkillStatus.retired}))
    st = (target.stats or SkillStats()).model_copy(update={"consecutive_failures": 0})
    return store.update(target.model_copy(update={"status": SkillStatus.active, "stats": st}))
