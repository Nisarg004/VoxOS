"""Skill versions (ADR-0017): bandit selection, suspension, healed versions, rollback."""

from __future__ import annotations

import random
from pathlib import Path

from voxos_brain.schemas.generated.common import Fingerprint
from voxos_brain.schemas.generated.skill import SkillStats, SkillStatus
from voxos_brain.skills.compiler import compile_recording
from voxos_brain.skills.heal import fp_key
from voxos_brain.skills.store import SkillStore
from voxos_brain.skills.versions import (
    SUSPEND_AFTER,
    choose_version,
    record_outcome,
    rollback,
    save_healed,
)

from .test_skill_compiler import form_recording


def _store(tmp_path: Path) -> SkillStore:
    store = SkillStore(tmp_path / "skills")
    s = compile_recording(form_recording(), title="Add a client").skill
    store.add(s.model_copy(update={"status": SkillStatus.active}))
    return store


def test_choose_prefers_the_version_that_works(tmp_path: Path) -> None:
    store = _store(tmp_path)
    v1 = store.get("add_a_client")
    assert v1 is not None
    store.update(v1.model_copy(update={"stats": SkillStats(runs=10, successes=2)}))
    store.add(v1.model_copy(update={"version": 2, "stats": SkillStats(runs=10, successes=9)}))
    rng = random.Random(7)
    picks = [choose_version(store, "add_a_client", rng).version for _ in range(200)]  # type: ignore[union-attr]
    assert picks.count(2) > 180, picks.count(2)
    # An untried version still gets explored sometimes.
    store.add(v1.model_copy(update={"version": 3, "stats": SkillStats()}))
    picks = [choose_version(store, "add_a_client", rng).version for _ in range(200)]  # type: ignore[union-attr]
    assert picks.count(3) > 5


def test_choose_skips_inactive_versions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.set_status("add_a_client", 1, SkillStatus.suspended)
    assert choose_version(store, "add_a_client") is None
    assert choose_version(store, "nothing_here") is None


def test_three_consecutive_failures_suspend(tmp_path: Path) -> None:
    store = _store(tmp_path)
    s = store.get("add_a_client")
    assert s is not None
    for _ in range(SUSPEND_AFTER - 1):
        s = record_outcome(store, s, False)
    assert s.status == SkillStatus.active
    s = record_outcome(store, s, True)
    s = record_outcome(store, s, False)
    s = record_outcome(store, s, False)
    assert s.status == SkillStatus.active, "a success resets the streak"
    s = record_outcome(store, s, False)
    assert s.status == SkillStatus.suspended
    assert store.get("add_a_client").status == SkillStatus.suspended  # type: ignore[union-attr]


def test_save_healed_makes_a_new_version_once(tmp_path: Path) -> None:
    store = _store(tmp_path)
    v1 = store.get("add_a_client")
    assert v1 is not None
    save_fp = next(
        s.action.target.fingerprint
        for s in v1.steps
        if s.action.target is not None
        and s.action.target.fingerprint
        and s.action.target.fingerprint.identifier == "form_save"
    )
    assert save_fp is not None
    new = Fingerprint(identifier="el-9", role="AXButton", title="Save changes")
    heals = {fp_key(save_fp): new}
    v2 = save_healed(store, v1, heals, now_ms=1234)
    assert v2.version == 2 and v2.status == SkillStatus.active
    assert v2.provenance.healed_from == 1 and v2.stats is not None and v2.stats.last_healed == 1234
    assert any(s.action.target and s.action.target.fingerprint == new for s in v2.steps)
    assert store.get("add_a_client", 1).steps == v1.steps  # type: ignore[union-attr]  # the old one is kept
    again = save_healed(store, v1, heals, now_ms=9999)
    assert again.version == 2 and len(store.versions("add_a_client")) == 2


def test_rollback_reactivates_and_retires_newer(tmp_path: Path) -> None:
    store = _store(tmp_path)
    v1 = store.get("add_a_client")
    assert v1 is not None
    store.update(
        v1.model_copy(
            update={"status": SkillStatus.suspended, "stats": SkillStats(runs=3, consecutive_failures=3)}
        )
    )
    store.add(v1.model_copy(update={"version": 2}))
    back = rollback(store, "add_a_client", 1)
    assert (
        back.status == SkillStatus.active and back.stats is not None and back.stats.consecutive_failures == 0
    )
    assert store.get("add_a_client", 2).status == SkillStatus.retired  # type: ignore[union-attr]
    assert choose_version(store, "add_a_client").version == 1  # type: ignore[union-attr]
