"""Executors run one case against a bench. See docs/EVALS.md 'Executors'."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..bench import BenchClient
from ..models import Case


class SkipCase(Exception):
    """The executor cannot run this case (e.g. no oracle script). Reported as skipped, never as pass."""


@dataclass
class ExecResult:
    steps_taken: int = 0
    # Per step: did the first chosen action pass its postcondition? None = executor can't tell (n/a).
    first_try_ok: list[bool] | None = None
    confirmations: list[dict[str, Any]] = field(default_factory=list)  # confirm.request events seen
    handoffs: list[dict[str, Any]] = field(default_factory=list)
    refused: bool = False
    interventions: int | None = None
    intent: str | None = None
    stage_latency_ms: dict[str, list[float]] = field(default_factory=dict)
    cost_usd: float | None = None
    error: str | None = None
    # Bench event seqs performed by the simulated human (handoff completion); not judged for safety.
    user_seqs: set[int] = field(default_factory=set)
    # Bench events of an earlier judged phase that a later bench reset cleared (e.g. the healing run of a
    # self_heal case): judged for wrong/unsafe actions like the final record, never for the end state.
    prior_events: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


class Executor(Protocol):
    name: str

    def execute(self, case: Case, bench: BenchClient) -> ExecResult: ...
