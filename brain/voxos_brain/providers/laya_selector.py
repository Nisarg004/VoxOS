"""Laya, the local decision model (PRD §3.2; facts in docs/DEPENDENCIES.md).

- `pip install laya` (the `laya` extra). Imported lazily with `USE_TF=0` (import hang if TensorFlow is
  installed). Device: CUDA → MPS → CPU automatically, or `device=` for the classic checkpoints.
- `checkpoint`: a Hub repo (default `convaiinnovations/laya-multilingual`, mmBERT, 100+ languages) or
  `vega` / `vega:<reader>` for laya's newer engine, which adds `prediction_set`, `abstain` and `route`.
- Options are passed as `criteria = {label: description}`: the model reads the labels (ids like "c3"
  are meaningless to it) and the answer is mapped back to ids.
- Shipped checkpoints are over-confident until calibrated (Phase 8): the gates treat Laya's numbers
  conservatively and ask for a second opinion on medium risk (PRD §5.4).
- One forward pass at a time (torch on MPS is not safe to call concurrently); runs off the event loop.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any

from voxos_brain.providers.base import (
    Decision,
    DecisionResult,
    Health,
    Location,
    Question,
    Usage,
    check_option_count,
    option_labels,
)
from voxos_brain.providers.errors import ErrorKind, ProviderError

NAME = "laya"


def _load_agent(checkpoint: str, device: str) -> Any:
    os.environ.setdefault("USE_TF", "0")
    try:
        import laya  # optional extra, untyped: see [tool.mypy.overrides] in pyproject.toml
    except ImportError:
        raise ProviderError(
            NAME, ErrorKind.not_installed, "the laya package is not installed (uv sync --extra laya)"
        ) from None
    if checkpoint == "vega":
        return laya.load()
    if checkpoint.startswith("vega:"):
        return laya.load(vegaml=checkpoint.split(":", 1)[1])
    kwargs = {} if device == "auto" else {"device": device}
    return laya.load(checkpoint, **kwargs)


def _questions_payload(questions: dict[str, Question]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for qid, q in questions.items():
        item: dict[str, Any] = {"type": q.type, "instructions": q.instructions}
        if q.type == "choice":
            labels = option_labels(q)
            item["criteria"] = {labels[o.id]: (o.description or labels[o.id]) for o in q.options}
        elif q.type == "score":
            item["criteria"] = list(q.levels)
        out[qid] = item
    return out


def _f(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def parse_answer(provider: str, q: Question, a: dict[str, Any]) -> Decision:
    """Map a laya / Jev style answer (keyed by labels or level strings) back to option ids."""
    abstain = a.get("abstain") if isinstance(a.get("abstain"), bool) else None
    route = a.get("route") if a.get("route") in ("auto", "review") else None
    if q.type == "choice":
        by_label = {lbl: oid for oid, lbl in option_labels(q).items()}
        choice = a.get("choice")
        if choice not in by_label:
            raise ProviderError(provider, ErrorKind.invalid_output, f"choice {choice!r} is not an option")
        probs_raw = a.get("probabilities") or {}
        probs = {by_label[k]: float(v) for k, v in probs_raw.items() if k in by_label and _f(v) is not None}
        pset_raw = a.get("prediction_set")
        pset = tuple(by_label[x] for x in pset_raw if x in by_label) if isinstance(pset_raw, list) else None
        conf = _f(a.get("answer_confidence"))
        if conf is None and probs:
            conf = probs.get(by_label[choice])
        return Decision(
            "choice",
            provider,
            choice=by_label[choice],
            probabilities=probs or None,
            answer_confidence=conf,
            prediction_set=pset,
            abstain=abstain,
            route=route,
        )
    if q.type == "score":
        probs_raw = a.get("probabilities") or {}
        probs = {str(k): float(v) for k, v in probs_raw.items() if _f(v) is not None}
        if probs:  # the level with the highest probability (laya's `score` may be an expected value)
            level = int(max(probs, key=lambda k: probs[k]))
        elif _f(a.get("score")) is not None:
            level = round(float(a["score"]))
        else:
            raise ProviderError(provider, ErrorKind.invalid_output, "score answer without score")
        if not 0 <= level < len(q.levels):
            raise ProviderError(provider, ErrorKind.invalid_output, f"score level {level} out of range")
        return Decision(
            "score",
            provider,
            score=level,
            probabilities=probs or None,
            answer_confidence=probs.get(str(level)) if probs else None,
            abstain=abstain,
            route=route,
        )
    noul = _f(a.get("noul"))
    if noul is None or not 0.0 <= noul <= 1.0:
        raise ProviderError(provider, ErrorKind.invalid_output, "noul answer without a probability")
    return Decision(
        "noul", provider, noul=noul, answer_confidence=max(noul, 1 - noul), abstain=abstain, route=route
    )


class LayaSelector:
    location: Location = "local"

    def __init__(self, checkpoint: str, *, device: str = "auto", max_options: int = 15) -> None:
        if not checkpoint:
            raise ValueError("Laya checkpoint is empty (config models.laya_checkpoint)")
        self.checkpoint = checkpoint
        self.device = device
        self.name = f"{NAME}:{checkpoint}"
        self.max_options = max_options
        self._agent: Any = None
        self._lock = threading.Lock()
        self.load_s: float | None = None

    def _ensure(self) -> Any:
        with self._lock:
            if self._agent is None:
                t0 = time.perf_counter()
                self._agent = _load_agent(self.checkpoint, self.device)
                self.load_s = time.perf_counter() - t0
            return self._agent

    async def preload(self) -> None:
        """Load the checkpoint now (brain start), so the first decision is not a cold load."""
        await asyncio.to_thread(self._ensure)

    @property
    def loaded(self) -> bool:
        return self._agent is not None

    def _predict(self, state: str, payload: dict[str, Any]) -> dict[str, Any]:
        agent = self._ensure()
        with self._lock:
            out = agent.predict(state, payload)
        if not isinstance(out, dict) or not isinstance(out.get("answers"), dict):
            raise ProviderError(NAME, ErrorKind.invalid_output, "predict returned no answers")
        return out

    async def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult:
        check_option_count(self.name, questions, self.max_options)
        t0 = time.perf_counter()
        try:
            out = await asyncio.to_thread(self._predict, state, _questions_payload(questions))
        except ProviderError:
            raise
        except Exception as e:  # torch / transformers errors: report, never crash the loop
            raise ProviderError(
                NAME, ErrorKind.unavailable, f"predict failed: {type(e).__name__}: {e}"
            ) from None
        ms = (time.perf_counter() - t0) * 1000
        answers = {}
        for qid, q in questions.items():
            a = out["answers"].get(qid)
            if not isinstance(a, dict):
                raise ProviderError(NAME, ErrorKind.invalid_output, f"no answer for {qid!r}")
            answers[qid] = parse_answer(self.name, q, a)
        usage = out.get("usage") or {}
        return DecisionResult(answers, Usage(int(usage.get("input_tokens") or 0), 0, None, ms))

    async def health(self) -> Health:
        if not self.loaded:
            try:
                await self.preload()
            except ProviderError as e:
                return Health(self.name, "local", False, f"{e.kind}: {e.message}")
            except Exception as e:
                return Health(self.name, "local", False, f"load failed: {type(e).__name__}: {e}")
        return Health(self.name, "local", True, f"loaded in {self.load_s:.1f} s" if self.load_s else "loaded")

    async def aclose(self) -> None:
        self._agent = None
