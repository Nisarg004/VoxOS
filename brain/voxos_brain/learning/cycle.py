"""Fine-tune → offline check → shadow → promotion → rollback (PRD §9.3, ADR-0021).

- **Training data**: hindsight labels of the active model's own decisions (one row per decision point), as
  Laya's `{state, questions, gold}` rows built with the selector's own question payload (what inference
  sees), in the candidate's wording. Decisions of the **test commands** (the calibration job's split) are
  never trained on: they are the offline check.
- **Fine-tune**: `laya.train.finetune` (it calibrates on its own slice and reports base vs fine-tuned on our
  test rows as `eval_data`). Manual trigger only; refuses below `[learning] finetune_min_rows` unless told
  otherwise (recorded).
- **Offline check**: the active version and the candidate answer every labelled test question again; accuracy,
  ECE, accuracy above p 0.90.
- **Shadow**: while a candidate is in shadow, every gate question is put to it too (logged `shadow = 1`). Its
  rows share the decision point's hindsight label, so active and candidate are compared on the same questions.
- **Promotion gate**: offline accuracy not lower; ≥ `shadow_min_tasks` tasks in shadow; shadow accuracy not
  lower than the active model's on the same labelled points. The suite run after promotion is compared with
  the one before (`voxos-eval compare`); a lower metric means rollback.
- **Live rollback**: after a promotion, when `rollback_min_tasks` tasks have ended, their success rate is
  compared with as many tasks before the promotion; a drop above `rollback_max_drop` rolls back by itself.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from voxos_brain.learning.calibration import _frac, _group
from voxos_brain.learning.hindsight import Label
from voxos_brain.learning.models import ModelRegistry, Version, Wording, render
from voxos_brain.providers.base import Option, Question, Selector, option_labels
from voxos_brain.providers.laya_selector import _questions_payload

log = logging.getLogger("voxos.learning.cycle")
ENDED = ("done", "failed", "cancelled")


class CycleError(ValueError):
    pass


def is_test(lab: Label, *, holdout_frac: float = 0.3, seed: int = 0) -> bool:
    """The calibration job's test commands: never trained on, used for the offline check."""
    return _frac(_group(lab), f"test{seed}") < holdout_frac


def question_of(lab: Label) -> Question:
    return Question(
        type="choice",
        instructions=lab.question,
        options=tuple(
            Option(
                id=str(o["id"]),
                label=str(o.get("label") or o["id"]),
                description=str(o.get("description") or ""),
            )
            for o in lab.options
        ),
    )


def training_row(lab: Label, wording: Wording) -> dict[str, Any]:
    q = question_of(lab)
    gold = option_labels(q)[lab.gold]
    return {
        "state": render(lab.state, wording),
        "questions": _questions_payload({"target": q}),
        "gold": {"target": {"probabilities": {gold: 1.0}}},
    }


def one_per_point(labels: Iterable[Label], provider: str) -> list[Label]:
    """The active model's live (non-shadow) rows: one per decision point."""
    return [lab for lab in labels if lab.provider == provider and not lab.shadow]


def write_jsonl(rows: Sequence[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def finetune(
    labels: Sequence[Label],
    *,
    provider: str,
    base_checkpoint: str,
    out_dir: Path,
    wording: Wording,
    min_rows: int,
    epochs: int = 4,
    device: str = "auto",
) -> dict[str, Any]:
    """Fine-tune the base checkpoint on the non-test labels; returns Laya's summary plus our counts."""
    mine = one_per_point(labels, provider)
    train = [lab for lab in mine if not is_test(lab)]
    test = [lab for lab in mine if is_test(lab)]
    if len(train) < min_rows:
        raise CycleError(f"{len(train)} training rows < {min_rows} ([learning] finetune_min_rows)")
    data, held = out_dir / "data" / "train.jsonl", out_dir / "data" / "test.jsonl"
    write_jsonl([training_row(lab, wording) for lab in train], data)
    write_jsonl([training_row(lab, wording) for lab in test], held)
    from laya import train as laya_train  # lazy: PyTorch

    base_dir = laya_train.resolve_checkpoint_dir(base_checkpoint)
    t0 = time.perf_counter()
    summary = laya_train.finetune(
        str(data),
        base_dir,
        str(out_dir / "model"),
        laya_train.TrainConfig(
            epochs=epochs,
            eval_data=str(held),
            shuffle_options=("choice",),
            # Laya's default effective batch is 64: on a few hundred rows that is a handful of updates
            # (its own warning). Small sets take one micro-batch per update.
            grad_accum=1 if len(train) < 1000 else 8,
        ),
        device=device,
    )
    return {
        "train_rows": len(train),
        "test_rows": len(test),
        "wording": wording,
        "seconds": round(time.perf_counter() - t0, 1),
        "laya": _jsonable(summary),
    }


def _jsonable(x: Any) -> Any:
    try:
        return json.loads(json.dumps(x, default=lambda o: repr(o)))
    except (TypeError, ValueError):
        return repr(x)


# ---------------------------------------------------------------------------------------------- offline
@dataclass(frozen=True)
class OfflineScore:
    version: str
    n: int
    accuracy: float
    ece: float
    accuracy_p90: float | None
    share_p90: float


async def offline(selector: Selector, version: str, test: Sequence[Label]) -> OfflineScore:
    """Re-ask every labelled test question (the gate's question, the version's wording)."""
    import numpy as np
    from laya import ece_score

    if not test:
        raise CycleError("no test decisions")
    conf: list[float] = []
    ok: list[float] = []
    for lab in test:
        d = (await selector.decide(lab.state, {"target": question_of(lab)})).answers["target"]
        p = (d.probabilities or {}).get(d.choice or "", d.answer_confidence or 0.0)
        conf.append(float(p))
        ok.append(1.0 if d.choice == lab.gold else 0.0)
    cs, ks = np.array(conf), np.array(ok)
    high = ks[cs >= 0.9]
    return OfflineScore(
        version,
        len(test),
        round(float(ks.mean()), 4),
        round(float(ece_score(cs, ks, bins=15)), 4),
        round(float(high.mean()), 4) if len(high) else None,
        round(float(np.mean(cs >= 0.9)), 4),
    )


# ---------------------------------------------------------------------------------------------- shadow
@dataclass(frozen=True)
class ShadowReport:
    shadow: str
    active: str
    tasks: int  # tasks with at least one shadow decision
    decisions: int
    agreement: float | None
    labelled_points: int
    active_accuracy: float | None
    shadow_accuracy: float | None
    shadow_only_right: int
    active_only_right: int


def shadow_report(
    labels: Sequence[Label], rows: Sequence[dict[str, Any]], *, active: str, shadow: str
) -> ShadowReport:
    """Compare active and shadow on the same decision points (by decision id → point via the labels)."""
    srows = [r for r in rows if r.get("shadow") and r["provider"] == shadow]
    arows = {
        (r["task_id"], r["step_id"], r["question"]): r
        for r in rows
        if not r.get("shadow") and r["provider"] == active
    }
    agree = [
        arows[k]["chosen"] == r["chosen"]
        for r in srows
        if (k := (r["task_id"], r["step_id"], r["question"])) in arows
    ]
    by_point: dict[str, dict[str, Label]] = {}
    for lab in labels:
        if (lab.provider == active and not lab.shadow) or (lab.provider == shadow and lab.shadow):
            by_point.setdefault(lab.point, {})["s" if lab.shadow else "a"] = lab
    pairs = [(p["a"], p["s"]) for p in by_point.values() if "a" in p and "s" in p]
    a_ok = sum(a.correct for a, _ in pairs)
    s_ok = sum(s.correct for _, s in pairs)
    return ShadowReport(
        shadow=shadow,
        active=active,
        tasks=len({r["task_id"] for r in srows}),
        decisions=len(srows),
        agreement=round(sum(agree) / len(agree), 4) if agree else None,
        labelled_points=len(pairs),
        active_accuracy=round(a_ok / len(pairs), 4) if pairs else None,
        shadow_accuracy=round(s_ok / len(pairs), 4) if pairs else None,
        shadow_only_right=sum(1 for a, s in pairs if s.correct and not a.correct),
        active_only_right=sum(1 for a, s in pairs if a.correct and not s.correct),
    )


def promotion_gate(
    candidate: Version, active: Version, shadow: ShadowReport, *, min_tasks: int
) -> tuple[bool, dict[str, Any]]:
    """PRD §9.3: not worse offline, ≥ min_tasks in shadow, not worse in shadow on the same points."""
    off_c = candidate.metrics.get("offline", {})
    off_a = active.metrics.get("offline_" + candidate.id) or active.metrics.get("offline", {})
    checks = {
        "offline_measured": bool(off_c) and bool(off_a),
        "offline_accuracy_not_lower": bool(off_c and off_a and off_c["accuracy"] >= off_a["accuracy"]),
        "shadow_tasks": shadow.tasks >= min_tasks,
        "shadow_labelled": shadow.labelled_points > 0,
        "shadow_accuracy_not_lower": (
            shadow.shadow_accuracy is not None
            and shadow.active_accuracy is not None
            and shadow.shadow_accuracy >= shadow.active_accuracy
        ),
    }
    evidence = {
        "checks": checks,
        "offline": {"candidate": off_c, "active": off_a},
        "shadow": asdict(shadow),
        "min_tasks": min_tasks,
    }
    return all(checks.values()), evidence


# ---------------------------------------------------------------------------------------------- rollback
def live_rollback(
    reg: ModelRegistry, tasks_db: Path, *, min_tasks: int, max_drop: float, now_ms: int | None = None
) -> str | None:
    """After a promotion: when `min_tasks` tasks have ended, compare their success rate with as many tasks
    before the promotion; roll back on a drop above `max_drop`. Returns the version now active if it rolled
    back."""
    since = reg.promoted_at()
    if since is None or reg.state.previous is None or not tasks_db.exists():
        return None
    con = sqlite3.connect(f"file:{tasks_db}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(ENDED))
        after = [
            r[0]
            for r in con.execute(
                f"SELECT status FROM tasks WHERE created_ms >= ? AND status IN ({marks})"  # noqa: S608
                " ORDER BY created_ms LIMIT ?",
                (since, *ENDED, min_tasks),
            )
        ]
        if len(after) < min_tasks:
            return None
        before = [
            r[0]
            for r in con.execute(
                f"SELECT status FROM tasks WHERE created_ms < ? AND status IN ({marks})"  # noqa: S608
                " ORDER BY created_ms DESC LIMIT ?",
                (since, *ENDED, min_tasks),
            )
        ]
    finally:
        con.close()
    if len(before) < min_tasks:
        return None
    rate_after = after.count("done") / len(after)
    rate_before = before.count("done") / len(before)
    if rate_before - rate_after > max_drop:
        reason = f"live success {rate_after:.2f} after promotion vs {rate_before:.2f} before"
        reason += f" ({min_tasks} tasks each)"
        log.warning("decision model rolled back", extra={"reason": reason})
        return reg.rollback(reason=reason)
    return None
