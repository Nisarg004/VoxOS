"""Calibration job (PRD §9.3 "calibration first", ADR-0020): does the decision model's confidence mean what it
says, and can a recalibration fitted on labelled decisions make it mean it better?

Input: hindsight labels (`learning.hindsight`) of one model's choice decisions. Each becomes a Laya
calibration record `(qtype, logits, target, k)`: the logged probabilities as log-probabilities (temperature
scaling of probabilities is temperature scaling of logits up to a constant) and a one-hot target on the gold
option.

**Splits, by command** (a command's decisions, e.g. every run of one eval case, stay on one side): a
**test** slice (default 30 %) that nothing is fitted or chosen on; on the rest, **5-fold cross-validation over
commands** picks the method by pooled out-of-fold ECE (one small validation slice was measured too noisy to
choose). Methods, all Laya's own code: `temperature` (`laya.fit_temperature_map`: one scalar, NLL-optimal),
`binning` (`laya.fit_binning_map`: per option-count bucket, confidence → empirical accuracy; for curves that a
single temperature can't straighten) and `none`. The chosen method is refitted on all non-test decisions and
scored on the test slice against the uncalibrated model, with a bootstrap over test commands for the
uncertainty of the ECE change.

Nothing here changes how VoxOS decides: the result is a *candidate* written to
`<support>/learning/calibration/`; installing it goes through shadow mode and the promotion gate (8b). The
§5.4 thresholds are only reported against the curves, never changed here.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from voxos_brain.learning.hindsight import Label

EPS = 1e-6
BINS = 10
CHOICE = 0  # laya.QTYPES["choice"]
Method = Literal["none", "temperature", "binning"]
Rec = tuple[int, list[float], list[float], int]


def _bucket(k: int) -> str:
    """`laya.common.temp_bucket(0, k)` without importing PyTorch."""
    return "choice:" + ("2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+")


@dataclass(frozen=True)
class Calibrator:
    method: Method = "none"
    temperature: float = 1.0
    binning: dict[str, dict[str, Any]] | None = None

    def top(self, rec: Rec) -> tuple[float, bool, float]:
        """(confidence of the pick, pick is right, probability of the right option)."""
        t = self.temperature if self.method == "temperature" else 1.0
        z = [x / t for x in rec[1]]
        m = max(z)
        e = [math.exp(x - m) for x in z]
        s = sum(e)
        p = [x / s for x in e]
        i = max(range(len(p)), key=p.__getitem__)
        gold = rec[2].index(1.0)
        conf = p[i]
        if self.method == "binning" and self.binning:
            entry = self.binning.get(_bucket(rec[3]))
            if entry:
                vals = entry["values"]
                b = min(int(conf * entry["bins"]), entry["bins"] - 1)
                conf = float(vals[b])
        return conf, i == gold, p[gold]


@dataclass(frozen=True)
class Metrics:
    n: int
    accuracy: float
    mean_confidence: float
    ece: float
    brier_top1: float
    nll: float


@dataclass(frozen=True)
class Bin:
    lo: float
    hi: float
    n: int
    confidence: float | None
    accuracy: float | None


@dataclass(frozen=True)
class ThresholdCheck:
    name: str
    p: float
    coverage_before: float
    accuracy_before: float | None
    coverage_after: float
    accuracy_after: float | None


@dataclass
class CalibrationResult:
    provider: str
    created_ms: int
    method: Method
    temperature: float
    binning: dict[str, dict[str, Any]] | None
    validation_ece: dict[str, float]  # pooled out-of-fold ECE per method (cross-validation)
    n_labels: int
    n_fit: int
    n_eval: int
    eval_commands: int
    label_sources: dict[str, int]
    data_sources: dict[str, int]
    before: Metrics
    after: Metrics
    test_by_method: dict[str, Metrics]
    curve_before: list[Bin]
    curve_after: list[Bin]
    ece_delta_ci: tuple[float, float] | None = None  # 95 % bootstrap interval of (after - before) on test
    thresholds: list[ThresholdCheck] = field(default_factory=list)
    holdout_frac: float = 0.3

    @property
    def improved(self) -> bool:
        return self.method != "none" and self.after.ece < self.before.ece

    def to_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["improved"] = self.improved
        return out


class NotEnoughData(ValueError):
    pass


def _record(lab: Label) -> Rec | None:
    ids = [str(o.get("id")) for o in lab.options]
    if lab.gold not in ids or not lab.probabilities or lab.chosen is None:
        return None
    logits = [math.log(max(float(lab.probabilities.get(i, 0.0)), EPS)) for i in ids]
    target = [1.0 if i == lab.gold else 0.0 for i in ids]
    return (CHOICE, logits, target, len(ids))


def _group(lab: Label) -> str:
    """The command a decision belongs to (state's first line), so repeated runs of one case share a side."""
    first = lab.state.split("\n", 1)[0].strip()
    return first if first.startswith("Task:") else (lab.task_id or first)


def _frac(key: str, salt: str) -> float:
    h = hashlib.sha256(f"{salt}:{key}".encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


NONE = Calibrator()


def metrics(recs: Sequence[Rec], cal: Calibrator = NONE) -> Metrics:
    """Top-1 metrics. ECE comes from Laya (`ece_score`, 15 bins, as `laya.train.evaluate_records`)."""
    import numpy as np
    from laya import ece_score  # lazy: PyTorch

    tops = [cal.top(r) for r in recs]
    conf = np.array([c for c, _, _ in tops])
    ok = np.array([1.0 if k else 0.0 for _, k, _ in tops])
    return Metrics(
        n=len(recs),
        accuracy=round(float(ok.mean()), 4),
        mean_confidence=round(float(conf.mean()), 4),
        ece=round(float(ece_score(conf, ok, bins=15)), 4),
        brier_top1=round(float(((conf - ok) ** 2).mean()), 4),
        nll=round(float(-sum(math.log(max(pg, EPS)) for _, _, pg in tops) / len(tops)), 4),
    )


def curve(recs: Sequence[Rec], cal: Calibrator = NONE) -> list[Bin]:
    """The reliability curve: per confidence bin, mean confidence vs accuracy."""
    tops = [cal.top(r) for r in recs]
    out = []
    for b in range(BINS):
        lo, hi = b / BINS, (b + 1) / BINS
        inside = [(c, k) for c, k, _ in tops if (lo <= c < hi) or (b == BINS - 1 and c == 1.0)]
        out.append(
            Bin(
                lo,
                hi,
                len(inside),
                round(sum(c for c, _ in inside) / len(inside), 4) if inside else None,
                round(sum(1 for _, k in inside if k) / len(inside), 4) if inside else None,
            )
        )
    return out


def _threshold(name: str, p: float, recs: Sequence[Rec], cal: Calibrator) -> ThresholdCheck:
    def at(c: Calibrator) -> tuple[float, float | None]:
        tops = [c.top(r) for r in recs]
        sel = [k for conf, k, _ in tops if conf >= p]
        return round(len(sel) / len(tops), 4), (round(sum(sel) / len(sel), 4) if sel else None)

    cb, ab = at(NONE)
    ca, aa = at(cal)
    return ThresholdCheck(name, p, cb, ab, ca, aa)


def fit(recs: Sequence[Rec], method: Method, *, bins: int = 5, min_bucket_n: int = 20) -> Calibrator:
    import laya  # lazy: PyTorch

    if method == "temperature":
        return Calibrator("temperature", float(laya.fit_temperature_map(list(recs))["temperature"][CHOICE]))
    if method == "binning":
        m = laya.fit_binning_map(list(recs), [1.0, 1.0, 1.0], {}, bins=bins, min_bucket_n=min_bucket_n)
        return Calibrator("binning", binning=m or None)
    return NONE


FOLDS = 5


def _ece(tops: Sequence[tuple[float, bool, float]]) -> float:
    import numpy as np
    from laya import ece_score  # lazy: PyTorch

    conf = np.array([c for c, _, _ in tops])
    ok = np.array([1.0 if k else 0.0 for _, k, _ in tops])
    return float(ece_score(conf, ok, bins=15))


def _cross_validated(groups: dict[str, list[Rec]], method: Method, seed: int) -> float:
    """Pooled out-of-fold ECE: each fold's commands are scored by a fit on the other folds."""
    folds: list[list[str]] = [[] for _ in range(FOLDS)]
    for g in sorted(groups):
        folds[min(int(_frac(g, f"fold{seed}") * FOLDS), FOLDS - 1)].append(g)
    tops: list[tuple[float, bool, float]] = []
    for k in range(FOLDS):
        held = [r for g in folds[k] for r in groups[g]]
        rest = [r for j, f in enumerate(folds) if j != k for g in f for r in groups[g]]
        if not held or not rest:
            continue
        cal = fit(rest, method)
        tops += [cal.top(r) for r in held]
    return round(_ece(tops), 4) if tops else math.nan


def _bootstrap(
    test: dict[str, list[Rec]], cal: Calibrator, seed: int, n: int = 1000
) -> tuple[float, float] | None:
    """95 % interval of ECE(after) - ECE(before), resampling test commands with replacement."""
    import random

    keys = sorted(test)
    if len(keys) < 5:
        return None
    rng = random.Random(seed)  # noqa: S311 (resampling, not security)
    deltas = []
    for _ in range(n):
        recs = [r for k in (rng.choice(keys) for _ in keys) for r in test[k]]
        deltas.append(_ece([cal.top(r) for r in recs]) - _ece([NONE.top(r) for r in recs]))
    deltas.sort()
    return round(deltas[int(0.025 * n)], 4), round(deltas[int(0.975 * n) - 1], 4)


def calibrate(
    labels: Iterable[Label],
    *,
    provider_prefix: str = "laya:",
    holdout_frac: float = 0.3,
    seed: int = 0,
    thresholds: dict[str, float] | None = None,
    min_eval: int = 30,
    methods: Sequence[Method] = ("none", "temperature", "binning"),
    bootstrap: int = 1000,
) -> CalibrationResult:
    """Choose a recalibration by cross-validation, score it on test commands (live, non-shadow decisions of
    one model; bench labels count: they are real decisions on real screens)."""
    mine = [lab for lab in labels if lab.provider.startswith(provider_prefix) and not lab.shadow]
    if not mine:
        raise NotEnoughData(f"no labelled decisions from {provider_prefix}*")
    fit_groups: dict[str, list[Rec]] = {}
    test_groups: dict[str, list[Rec]] = {}
    for lab in mine:
        rec = _record(lab)
        if rec is None:
            continue
        g = _group(lab)
        side = test_groups if _frac(g, f"test{seed}") < holdout_frac else fit_groups
        side.setdefault(g, []).append(rec)
    train = [r for rs in fit_groups.values() for r in rs]
    test = [r for rs in test_groups.values() for r in rs]
    if len(test) < min_eval or len(train) < min_eval:
        raise NotEnoughData(f"{len(train)} fit / {len(test)} test decisions (need ≥ {min_eval})")
    val_ece: dict[str, float] = {m: _cross_validated(fit_groups, m, seed) for m in methods}

    def key(m: Method) -> float:
        return val_ece[m] if not math.isnan(val_ece[m]) else math.inf

    chosen: Method = min(methods, key=key)
    cal = fit(train, chosen)
    sources: dict[str, int] = {}
    data: dict[str, int] = {}
    for lab in mine:
        sources[lab.label_source] = sources.get(lab.label_source, 0) + 1
        data[lab.source] = data.get(lab.source, 0) + 1
    res = CalibrationResult(
        provider=mine[0].provider,
        created_ms=int(time.time() * 1000),
        method=chosen,
        temperature=round(cal.temperature, 4),
        binning=cal.binning,
        validation_ece=val_ece,
        n_labels=len(mine),
        n_fit=len(train),
        n_eval=len(test),
        eval_commands=len(test_groups),
        label_sources=sources,
        data_sources=data,
        before=metrics(test),
        after=metrics(test, cal),
        test_by_method={m: metrics(test, fit(train, m)) for m in methods},
        curve_before=curve(test),
        curve_after=curve(test, cal),
        ece_delta_ci=_bootstrap(test_groups, cal, seed, bootstrap) if chosen != "none" else None,
        holdout_frac=holdout_frac,
    )
    for name, p in (thresholds or {}).items():
        res.thresholds.append(_threshold(name, p, test, cal))
    return res


def save(res: CalibrationResult, folder: Path) -> Path:
    """Writes the candidate calibration (not installed: ADR-0020) as JSON, 0600."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"calibration-{res.created_ms}.json"
    path.write_text(json.dumps(res.to_json(), indent=2, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    return path


def report_md(res: CalibrationResult) -> str:
    b, a = res.before, res.after

    def row(name: str, x: float, y: float) -> str:
        return f"| {name} | {x:.4f} | {y:.4f} | {'better' if y < x else ('same' if x == y else 'worse')} |"

    md = [
        f"# Calibration: {res.provider}",
        "",
        f"- Labelled decisions: {res.n_labels} ({res.label_sources}; data: {res.data_sources})",
        f"- Split by command: fit {res.n_fit}, **test {res.n_eval}** decisions "
        f"({res.eval_commands} commands nothing was fitted or chosen on)",
        f"- Method chosen by {FOLDS}-fold cross-validation over commands (pooled out-of-fold ECE): "
        + ", ".join(f"{m} {v:.4f}" for m, v in res.validation_ece.items())
        + f" → **{res.method}**"
        + (f" (T = {res.temperature})" if res.method == "temperature" else ""),
        "",
        f"| Test metric | Uncalibrated | {res.method} | |",
        "|---|---|---|---|",
        row("ECE (15 bins)", b.ece, a.ece),
        row("Brier (top-1)", b.brier_top1, a.brier_top1),
        *(
            [
                f"| ECE change, 95 % bootstrap over test commands | | {res.ece_delta_ci[0]:+.4f} to "
                f"{res.ece_delta_ci[1]:+.4f} | "
                + ("below 0: an improvement" if res.ece_delta_ci[1] < 0 else "includes 0")
                + " |"
            ]
            if res.ece_delta_ci
            else []
        ),
        f"| Accuracy (top-1) | {b.accuracy:.4f} | {a.accuracy:.4f} | never changed by recalibration |",
        f"| Mean confidence | {b.mean_confidence:.4f} | {a.mean_confidence:.4f} | |",
        "",
        "Every method on the test slice (for the record; the choice was made by cross-validation):",
        "",
        "| Method | ECE | Brier (top-1) | NLL of the right option |",
        "|---|---|---|---|",
        *(f"| {m} | {x.ece:.4f} | {x.brier_top1:.4f} | {x.nll:.4f} |" for m, x in res.test_by_method.items()),
        "",
        "## Reliability curve (test)",
        "",
        "| Confidence bin | n before | conf → acc before | n after | conf → acc after |",
        "|---|---|---|---|---|",
    ]

    def cell(bn: Bin) -> str:
        return "—" if bn.n == 0 else f"{bn.confidence:.2f} → {bn.accuracy:.2f}"

    for x, y in zip(res.curve_before, res.curve_after, strict=True):
        md.append(f"| {x.lo:.1f} to {x.hi:.1f} | {x.n} | {cell(x)} | {y.n} | {cell(y)} |")
    if res.thresholds:
        md += [
            "",
            "## §5.4 thresholds against the curve (reported, not changed)",
            "",
            "| Threshold | p ≥ | share above, before | accuracy above, before | share above, after "
            "| accuracy above, after |",
            "|---|---|---|---|---|---|",
        ]
        for t in res.thresholds:

            def acc(v: float | None) -> str:
                return "—" if v is None else f"{v:.3f}"

            md.append(
                f"| {t.name} | {t.p} | {t.coverage_before:.3f} | {acc(t.accuracy_before)} | "
                f"{t.coverage_after:.3f} | {acc(t.accuracy_after)} |"
            )
    return "\n".join(md) + "\n"
