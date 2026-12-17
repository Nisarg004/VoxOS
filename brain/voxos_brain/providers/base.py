"""Provider protocols and the types they exchange (PRD §3.2: every capability behind a Protocol).

- `StructuredLLM`: the planner and the VLM. Returns output validated against a Pydantic model.
- `Selector`: typed decisions (choice / score / noul) over ≤15 options. Laya is the default (local); the LLM
  selector and Jev are second opinions (PRD §5.4).

Choice options carry a caller id (e.g. a candidate id) and a human-readable label. Selectors decide on
labels, because opaque ids like "c3" give a decision model nothing to read (measured in S5:
docs/DEPENDENCIES.md), and answer in ids.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from voxos_brain.providers.errors import ErrorKind, ProviderError

Location = Literal["cloud", "local"]
QuestionType = Literal["choice", "score", "noul"]
Route = Literal["auto", "review"]

M = TypeVar("M", bound=BaseModel)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # as reported by the provider; None when it does not report one
    latency_ms: float = 0.0
    cached_input_tokens: int = 0  # prompt tokens read from the provider's cache


@dataclass(frozen=True)
class Health:
    provider: str
    location: Location
    ok: bool
    detail: str = ""
    latency_ms: float = 0.0


@dataclass(frozen=True)
class LLMResult[T]:
    value: T
    usage: Usage
    model: str  # the model id the provider reports it actually used
    attempts: int  # 1, or 2 when the repair attempt was needed


class Image(BaseModel):
    """An image for a vision call (PNG or JPEG bytes)."""

    model_config = ConfigDict(frozen=True)
    data: bytes
    media_type: Literal["image/png", "image/jpeg"] = "image/png"


class StructuredLLM(Protocol):
    name: str
    location: Location

    async def complete_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]: ...

    async def health(self) -> Health: ...

    async def aclose(self) -> None: ...


class StreamingLLM(StructuredLLM, Protocol):
    """A StructuredLLM that can also stream its reply (ADR-0032): text deltas go to `on_text` as they
    arrive."""

    async def stream_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        on_text: Callable[[str], None],
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]: ...


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    description: str = ""


class Question(BaseModel):
    """One typed question. `options` for choice; `levels` (low → high) for score; neither for noul."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    type: QuestionType
    instructions: str = Field(min_length=1)
    options: tuple[Option, ...] = ()
    levels: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _shape(self) -> Question:
        if self.type == "choice":
            if len(self.options) < 2:
                raise ValueError("a choice question needs at least 2 options")
            if len({o.id for o in self.options}) != len(self.options):
                raise ValueError("option ids must be unique")
        elif self.options:
            raise ValueError(f"a {self.type} question takes no options")
        if self.type == "score" and len(self.levels) < 2:
            raise ValueError("a score question needs at least 2 levels")
        if self.type != "score" and self.levels:
            raise ValueError(f"a {self.type} question takes no levels")
        return self


@dataclass(frozen=True)
class Decision:
    type: QuestionType
    provider: str
    choice: str | None = None  # option id (choice)
    score: int | None = None  # level index (score)
    noul: float | None = None  # P(yes) (noul); the LLM selector reports 1.0 / 0.0
    # Probability per option id (choice) or per level index as str (score). None when the provider
    # gives no probabilities (the LLM selector): such a decision can agree or disagree, never gate alone.
    probabilities: dict[str, float] | None = None
    answer_confidence: float | None = None  # probability of the reported answer
    prediction_set: tuple[str, ...] | None = None  # conformal set (Laya vega engine only)
    abstain: bool | None = None
    route: Route | None = None

    def margin(self) -> float | None:
        """Top probability minus the second (PRD §5.4 act-direct rule)."""
        if not self.probabilities:
            return None
        ps = sorted(self.probabilities.values(), reverse=True)
        return ps[0] - (ps[1] if len(ps) > 1 else 0.0)


@dataclass(frozen=True)
class DecisionResult:
    answers: dict[str, Decision]
    usage: Usage = field(default_factory=Usage)


class Selector(Protocol):
    name: str
    location: Location

    async def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult: ...

    async def health(self) -> Health: ...

    async def aclose(self) -> None: ...


def check_option_count(provider: str, questions: dict[str, Question], max_options: int) -> None:
    """PRD §3.2: prune to ≤15 candidates before deciding; refuse rather than silently truncate."""
    for qid, q in questions.items():
        if len(q.options) > max_options:
            raise ProviderError(
                provider,
                ErrorKind.unsupported,
                f"question {qid!r} has {len(q.options)} options; the limit is {max_options} (prune first)",
            )


def option_labels(q: Question) -> dict[str, str]:
    """Unique, readable label per option id. Duplicate labels get a position suffix so a decision on a
    label maps back to exactly one id."""
    seen: dict[str, int] = {}
    for o in q.options:
        seen[o.label] = seen.get(o.label, 0) + 1
    out: dict[str, str] = {}
    counts: dict[str, int] = {}
    for o in q.options:
        if seen[o.label] == 1:
            out[o.id] = o.label
        else:
            counts[o.label] = counts.get(o.label, 0) + 1
            out[o.id] = f"{o.label} #{counts[o.label]}"
    if len(set(out.values())) != len(out):  # a suffix collided with a real label: fall back to ids
        out = {o.id: f"{o.label} [{o.id}]" for o in q.options}
    return out
