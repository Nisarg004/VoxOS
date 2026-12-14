"""Hindsight labels (PRD §9.3, ADR-0020): which option was right, decided after the fact.

A **decision point** is one question asked about one screen: the rows of every model asked it (Laya, the
second opinion, a shadow candidate) share task, step and question, and get the same label. The label is,
strongest first:

1. **user**: the user picked an element when asked (`user_correction`);
2. **outcome**: the step acted on `executed` and its postcondition passed;
3. **hindsight**: the step failed, and a later decision point of the same task with the same question was
   labelled by 1 or 2 with an option this one also offered (matched by id, else by its label text).

Everything else stays unlabelled: a failed step on its own says what was wrong, not what was right, and rows
from before the decision log recorded `executed` (schema v1) can't say which option their outcome is about.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

LabelSource = Literal["user", "outcome", "hindsight"]
NONE_OPTION = "none"


@dataclass(frozen=True)
class Label:
    decision_id: int
    ts_ms: int
    task_id: str | None
    question: str
    state: str
    options: list[dict[str, Any]]
    probabilities: dict[str, float]
    chosen: str | None  # the model's pick
    gold: str  # the right option id
    label_source: LabelSource
    provider: str
    shadow: bool
    source: str  # live | bench
    point: str = ""  # the decision point (task, step, question, options): shared by every model asked it

    @property
    def correct(self) -> bool:
        return self.chosen == self.gold

    @property
    def confidence(self) -> float:
        """The model's probability for its own pick (what the gate thresholds are compared with)."""
        if self.chosen is None:
            return 0.0
        return float(self.probabilities.get(self.chosen, 0.0))


@dataclass
class LabelStats:
    points: int = 0
    labelled_points: int = 0
    by_source: dict[str, int] | None = None
    no_executed: int = 0  # passed, but the row predates `executed` (v1)
    failed_unresolved: int = 0
    pending: int = 0


def _key(r: dict[str, Any]) -> tuple[Any, ...]:
    ids = tuple(sorted(str(o.get("id")) for o in r["options"]))
    return (r["task_id"], r["step_id"], r["question"], ids)


def _label_of(option_id: str, options: list[dict[str, Any]]) -> str | None:
    return next((str(o.get("label")) for o in options if str(o.get("id")) == option_id), None)


def _direct(rows: list[dict[str, Any]]) -> tuple[str, LabelSource] | None:
    for r in rows:
        c = r.get("user_correction")
        if c and c != NONE_OPTION and c in {str(o.get("id")) for o in r["options"]}:
            return c, "user"
    for r in rows:
        if r.get("outcome") == "pass" and r.get("executed"):
            return str(r["executed"]), "outcome"
    return None


def label(rows: Iterable[dict[str, Any]], *, question_type: str = "choice") -> tuple[list[Label], LabelStats]:
    """Labels for every row of a decision log (`DecisionLog.rows()`), shadow rows included."""
    points: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r["question_type"] == question_type and r.get("options"):
            points[_key(r)].append(r)
    ordered = sorted(points.items(), key=lambda kv: min(int(x["id"]) for x in kv[1]))
    gold: dict[tuple[Any, ...], tuple[str, LabelSource]] = {}
    stats = LabelStats(points=len(ordered))
    for key, rs in ordered:
        d = _direct(rs)
        if d is not None:
            gold[key] = d
    # Hindsight: a failed point takes the label of a later point of the same task and question.
    for i, (key, rs) in enumerate(ordered):
        if key in gold:
            continue
        live = [r for r in rs if not r.get("shadow")]
        outcomes = {r.get("outcome") for r in live}
        if "fail" not in outcomes:
            if any(r.get("outcome") == "pass" and not r.get("executed") for r in live):
                stats.no_executed += 1
            else:
                stats.pending += 1
            continue
        task, _step, question, _ids = key
        opts = rs[0]["options"]
        found = None
        for later_key, later_rs in ordered[i + 1 :]:
            if later_key[0] != task or later_key[2] != question or later_key not in gold:
                continue
            gid, src = gold[later_key]
            if src == "hindsight":
                continue
            if gid in {str(o.get("id")) for o in opts}:
                found = gid
            else:
                text = _label_of(gid, later_rs[0]["options"])
                same = [str(o.get("id")) for o in opts if text is not None and str(o.get("label")) == text]
                found = same[0] if len(same) == 1 else None
            if found:
                break
        if found:
            gold[key] = (found, "hindsight")
        else:
            stats.failed_unresolved += 1
    out: list[Label] = []
    by_source: dict[str, int] = defaultdict(int)
    for key, rs in ordered:
        if key not in gold:
            continue
        gid, src = gold[key]
        by_source[src] += 1
        for r in rs:
            out.append(
                Label(
                    decision_id=int(r["id"]),
                    ts_ms=int(r["ts_ms"]),
                    task_id=r.get("task_id"),
                    question=r["question"],
                    state=str((r.get("state_summary") or {}).get("state", "")),
                    options=r["options"],
                    probabilities={str(k): float(v) for k, v in (r.get("probabilities") or {}).items()},
                    chosen=r.get("chosen"),
                    gold=gid,
                    label_source=src,
                    provider=r["provider"],
                    shadow=bool(r.get("shadow")),
                    source=str(r.get("source") or "live"),
                    point=json.dumps(key, default=str),
                )
            )
    stats.labelled_points = len(gold)
    stats.by_source = dict(by_source)
    return out, stats
