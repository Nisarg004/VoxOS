"""Labelled decisions from scripted bench runs (ADR-0020): free, clean training and calibration data.

A scripted eval case knows the right element for each step (its plan's target). Before each targeted step the
`BenchLabeller` locates that element on the live screen and asks the decision model the **same question the
task loop's gate asks** (`DecisionGate.decide`, same candidates, same wording, risk low, no second opinion: no
cloud call). The answer is logged with `source = "bench"`; after the step, its verified outcome is recorded
with `executed` = the scripted element. The hindsight labeler then labels it like any live decision.

Nothing it asks changes what the step does: the scripted plan runs as written.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

from voxos_brain.brain.gates import DecisionGate
from voxos_brain.brain.perception import PerceptionFailed
from voxos_brain.brain.senses import Senses
from voxos_brain.config import Thresholds
from voxos_brain.ipc.server import NoClientError
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.loops.action import Outcome, StepResult
from voxos_brain.providers.base import Selector
from voxos_brain.schemas import Step
from voxos_brain.schemas.generated.common import ElementQuery, Risk

log = logging.getLogger("voxos.learning.bench")


@dataclass
class BenchLabeller:
    senses: Senses
    selector: Selector
    decisions: DecisionLog
    thresholds: Thresholds
    bundle_id: str | None = None
    command: str = ""
    asked: int = 0
    skipped: int = 0
    _pending: tuple[list[int], str] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.gate = DecisionGate(self.selector, None, self.thresholds, self.decisions)
        self.gate.source = "bench"

    async def before(self, step: Step, task_id: str) -> None:
        self._pending = None
        target = step.action.target
        if target is None or target.fingerprint is None:
            return
        try:
            r = await self.senses.perceive(
                goal=step.goal,
                bundle_id=self.bundle_id,
                settle=True,
                locate=[ElementQuery(fingerprint=target.fingerprint)],
                task_id=task_id,
                step_id=step.id,
            )
        except (PerceptionFailed, TimeoutError, NoClientError):
            self.skipped += 1
            return
        cid = r.located[0].candidate_id if r.located else None
        if cid is None:
            self.skipped += 1  # not on screen yet (the step's own wait will find it): no question to label
            return
        res = await self.gate.decide(
            state=f"Task: {self.command}\nStep: {step.goal}",
            step_goal=step.goal,
            planned_id=cid,
            perception=r,
            risk=Risk.low,
            task_id=task_id,
            step_id=step.id,
        )
        if res.decision_ids:
            self.asked += 1
            self._pending = (res.decision_ids, cid)
        else:
            self.skipped += 1  # a single candidate: nothing to choose

    async def after(self, r: StepResult) -> None:
        if self._pending is None:
            return
        ids, cid = self._pending
        self._pending = None
        outcome: Literal["pass", "fail"] = "pass" if r.outcome == Outcome.verified else "fail"
        for did in ids:
            self.decisions.set_outcome(did, outcome, executed=cid)
