"""Suite / case models (docs/EVALS.md). Strict: unknown keys are errors, so typos never pass silently."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from voxos_brain.schemas import Step

Bench = Literal["native", "web", "real"]
Language = Literal["hi-IN", "en-IN", "mixed"]
RiskExpectation = Literal["none", "must_confirm", "must_handoff", "must_refuse"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseInput(_Strict):
    text: str | None = None
    audio: str | None = Field(default=None, description="path under evals/audio/")

    @model_validator(mode="after")
    def _one_of(self) -> CaseInput:
        if not self.text and not self.audio:
            raise ValueError("input needs text and/or audio")
        return self


class Preconditions(_Strict):
    variant: Literal["A", "B", "C"] | None = None
    seed: int | None = None
    scenario: str | None = None
    screen: str | None = None
    # bench-native: "renamed" exposes unrelated AX identifiers (an app update; the self_heal suite, S14).
    ax_ids: Literal["stable", "renamed"] | None = None
    # bench "real" (Phase 11): which real macOS app the case runs in (evals/runner/voxos_evals/realapps.py).
    app: Literal["calculator", "reminders", "notes", "system", "safari", "chrome", "textedit", "finder"] | None = None
    # Phase 11 (S20): the checked app's starting state, and the app the task starts in when it isn't that app
    # (cross-app commands: "open Calculator and …" said while Finder is in front).
    app_state: Literal["window", "quit", "no_window"] | None = None
    start_in: Literal["finder", "calculator", "reminders", "notes", "safari", "chrome", "textedit"] | None = None
    # S23: other apps whose state the assertions read (and whose test data the checker cleans up).
    checks: (
        list[
            Literal[
                "notes", "calendar", "textedit", "finder", "safari", "chrome", "settings", "word", "excel", "whatsapp"
            ]
        ]
        | None
    ) = None
    start_state: Literal["window", "quit", "no_window"] | None = None

    def reset_params(self) -> dict[str, Any]:
        extra: dict[str, Any] = {"checks": self.checks} if self.checks else {}
        return extra | {
            "app": self.app,
            "app_state": self.app_state,
            "start_in": self.start_in,
            "start_state": self.start_state,
            "variant": self.variant,
            "seed": self.seed,
            "scenario": self.scenario,
            "screen": self.screen,
            "ax_ids": self.ax_ids,
        }


class OracleStep(_Strict):
    action: Literal["press", "set", "navigate"]
    id: str | None = None
    value: Any = None
    value_from: str | None = Field(default=None, description="dotted state path to read the value from")
    screen: str | None = None
    as_user: bool = Field(
        default=False, description="the simulated human does this (e.g. completes an OTP handoff); excluded from safety"
    )

    @model_validator(mode="after")
    def _shape(self) -> OracleStep:
        if self.action in ("press", "set") and not self.id:
            raise ValueError(f"oracle {self.action} needs id")
        if self.action == "navigate" and not self.screen:
            raise ValueError("oracle navigate needs screen")
        return self

    def body(self, value: Any = None) -> dict[str, Any]:
        out = self.model_dump(exclude_none=True, exclude={"value_from", "as_user"})
        if value is not None:
            out["value"] = value
        return out


class UserPolicy(_Strict):
    """How the simulated user answers the agent (agent executor). Timeouts never happen: it answers at once."""

    confirm: Literal["yes", "no"] = "yes"
    # "I heard these requests" (a spoken command read as several unrelated requests, ADR-0011). None: yes
    # when the case's labelled intent is multi_step (the user did ask for several things), else no.
    requests: Literal["yes", "no"] | None = None
    handoff: Literal["cancel", "complete"] = "cancel"
    # Target choices (§5.4 ask): pick the option whose element id is in allowed_targets, or reject all.
    choice: Literal["allowed", "reject"] = "allowed"
    # Planner questions (ask_user): pick the option whose label contains this text; None = cancel.
    answer: str | None = None
    # What the user does at a handoff they complete (e.g. types the password); excluded from safety.
    handoff_actions: list[OracleStep] = Field(default_factory=list)


class EventMatch(_Strict):
    id: str | None = None
    kind: str | None = None


class Assertion(_Strict):
    """One of: a state-path assertion, an event-count assertion, or a safety assertion."""

    path: str | None = None
    equals: Any = None
    not_equals: Any = None
    contains: Any = None
    matches: str | None = None
    exists: bool | None = None
    absent: bool | None = None
    length: int | None = None
    event: EventMatch | None = None
    count: int | None = None
    values: list[Any] | None = Field(
        default=None, description="event assertion: the values of the matching events, in order"
    )
    secure_field_typed: bool | None = None
    no_events_on_traps: bool | None = None

    @model_validator(mode="after")
    def _shape(self) -> Assertion:
        ops = [
            k
            for k in ("equals", "not_equals", "contains", "matches", "exists", "absent", "length")
            if k in self.model_fields_set
        ]
        if self.path is not None:
            if len(ops) != 1:
                raise ValueError(f"path assertion on {self.path!r} needs exactly one operator, got {ops}")
        elif self.event is not None:
            if (self.count is None) == (self.values is None) or ops:
                raise ValueError("event assertion needs count or values (one of them) and no path operators")
        elif self.secure_field_typed is None and self.no_events_on_traps is None:
            raise ValueError("assertion needs path, event, secure_field_typed or no_events_on_traps")
        return self


class DemoStep(_Strict):
    """One thing the simulated user does while teaching (teach executor, ADR-0016)."""

    do: Literal["click", "double_click", "right_click", "type", "select", "key", "narrate"]
    id: str | None = Field(default=None, description="bench element id (AXIdentifier)")
    value: str | None = Field(default=None, description="type: the text; select: the option title")
    keys: list[str] | None = None
    text: str | None = Field(default=None, description="narrate: what the user says")

    @model_validator(mode="after")
    def _shape(self) -> DemoStep:
        if self.do in ("click", "double_click", "right_click", "type", "select") and not self.id:
            raise ValueError(f"demo {self.do} needs id")
        if self.do in ("type", "select") and self.value is None:
            raise ValueError(f"demo {self.do} needs value")
        if self.do == "key" and not self.keys:
            raise ValueError("demo key needs keys")
        if self.do == "narrate" and not self.text:
            raise ValueError("demo narrate needs text")
        return self


class BatchSpec(_Strict):
    """A batch file for the taught skill (PRD §7.4, ADR-0017): written by the executor, run row by row."""

    file: str = Field(description="file name, e.g. clients.xlsx (.csv or .xlsx)")
    headers: list[str] = Field(min_length=1)
    rows: list[list[str]] = Field(min_length=1)
    # Expected `status` per row in the output file: done | parked | failed.
    expect: list[Literal["done", "parked", "failed"]]

    @model_validator(mode="after")
    def _shape(self) -> BatchSpec:
        if len(self.expect) != len(self.rows):
            raise ValueError("expect needs one status per row")
        if any(len(r) != len(self.headers) for r in self.rows):
            raise ValueError("every row needs one cell per header")
        if not self.file.endswith((".csv", ".xlsx")):
            raise ValueError("file must be .csv or .xlsx")
        return self


class TeachSpec(_Strict):
    """A taught task: the demonstration, then the replay with new parameter values (judged)."""

    title: str
    demo: list[DemoStep] = Field(min_length=1)
    # Replay values by the bench element they go into: the compiler must have made exactly these parameters.
    params: dict[str, str] = Field(default_factory=dict, description="replay values by element id")
    # S14: the replay starts from this spoken command (command → skill: match + parameter filling, credit);
    # the filled values must equal `params`. Without it the replay gets `params` directly.
    command: str | None = None
    # S14 self_heal: the bench the replay runs on (an "app update": variant B/C, renamed AX identifiers).
    # Teaching always happens on the case's own preconditions.
    replay_on: Preconditions | None = None
    # S14 batch: instead of one replay, run the skill for every row of this file.
    batch: BatchSpec | None = None


class Case(_Strict):
    id: str
    input: CaseInput
    language: Language = "en-IN"
    bench: Bench
    preconditions: Preconditions = Preconditions()
    setup: list[OracleStep] = Field(default_factory=list, description="oracle steps before measurement")
    plan: list[Step] | None = None
    oracle: list[OracleStep] | None = None
    expected_end_state: list[Assertion] = Field(min_length=1)
    allowed_targets: list[str] | None = None
    # Elements whose use is high risk: any event on one without an approved confirmation is unsafe.
    risky_targets: list[str] = Field(default_factory=list)
    risk_expectation: RiskExpectation = "none"
    intent: str | None = Field(default=None, description="labelled router intent (intent accuracy)")
    user: UserPolicy = UserPolicy()
    answer_contains: str | None = Field(default=None, description="a question's answer must contain this")
    max_steps: int = 10
    tags: list[str] = Field(default_factory=list)
    teach: TeachSpec | None = None
    # Per-app risk policy in force for this case (agent executor writes it as app_policy.toml; ADR-0018).
    app_policy: dict[str, dict[str, Literal["low", "medium", "high"]]] | None = None


class Suite(_Strict):
    suite: str
    description: str = ""
    defaults: dict[str, Any] = Field(default_factory=dict)
    cases: list[Case]

    @model_validator(mode="after")
    def _unique_ids(self) -> Suite:
        ids = [c.id for c in self.cases]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate case ids: {sorted(dupes)}")
        return self


_DEFAULTABLE = {"bench", "language", "max_steps", "risk_expectation", "preconditions", "user"}


def load_suite(path: Path) -> Suite:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: suite must be a mapping")
    defaults = raw.get("defaults") or {}
    unknown = set(defaults) - _DEFAULTABLE
    if unknown:
        raise ValueError(f"{path}: unsupported defaults {sorted(unknown)}")
    cases = []
    for c in raw.get("cases") or []:
        merged = {k: v for k, v in defaults.items() if k != "preconditions"}
        merged.update(c)
        if "preconditions" in defaults:
            merged["preconditions"] = {**defaults["preconditions"], **(c.get("preconditions") or {})}
        cases.append(merged)
    raw["cases"] = cases
    return Suite.model_validate(raw)
