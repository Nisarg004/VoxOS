"""`python -m voxos_brain providers [--live]`: provider health, and one real call each.

Without --live only free checks run (OpenRouter GET /key + model list, Laya load).
--live makes one small planner call, one second-opinion decision (Jev Router) and one Laya decision,
and reports latency, tokens and the cost OpenRouter reports. Nothing here prints a key.
"""

from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any

from pydantic import BaseModel, ConfigDict

from voxos_brain.config import Config
from voxos_brain.providers.base import DecisionResult, Option, Question, Selector
from voxos_brain.providers.errors import ProviderError
from voxos_brain.providers.registry import ProviderSet, build_providers
from voxos_brain.providers.secrets import SecretStore, default_secrets


class SmokePlan(BaseModel):
    """A tiny structured reply: enough to prove schema-constrained output end to end."""

    model_config = ConfigDict(extra="forbid")
    app: str
    steps: list[str]
    risk: str


SMOKE_SYSTEM = (
    "You plan computer actions. Reply with JSON only. `app` is the app to use, `steps` are at most 3 short "
    "imperative steps, `risk` is one of low, medium, high."
)
SMOKE_USER = "Goal: open TextEdit and save the current document."

SMOKE_QUESTIONS = {
    "target": Question(
        type="choice",
        instructions="Which on-screen element should be used to: Save the document?",
        options=(
            Option(id="c1", label="Save", description="button in toolbar"),
            Option(id="c2", label="Delete", description="button in toolbar"),
            Option(id="c3", label="Name", description="text field"),
            Option(id="c4", label="Cancel", description="button"),
        ),
    ),
}
SMOKE_STATE = "Goal: Save the document"


def _decision(res: DecisionResult) -> dict[str, Any]:
    d = res.answers["target"]
    return {
        "choice": d.choice,
        "answer_confidence": d.answer_confidence,
        "margin": d.margin(),
        "route": d.route,
        "latency_ms": round(res.usage.latency_ms, 1),
        "input_tokens": res.usage.input_tokens,
        "cost_usd": res.usage.cost_usd,
    }


async def _try_decide(sel: Selector) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        res = await sel.decide(SMOKE_STATE, SMOKE_QUESTIONS)
    except ProviderError as e:
        return {
            "ok": False,
            "error": f"{e.kind}: {e.message}",
            "ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    out = _decision(res)
    return {"ok": out["choice"] == "c1", **out}


async def run(cfg: Config, *, live: bool, secrets: SecretStore | None = None) -> dict[str, Any]:
    secrets = secrets or default_secrets()
    ps: ProviderSet = build_providers(cfg, secrets)
    report: dict[str, Any] = {"mode": cfg.mode, "health": {}}
    try:
        for comp, h in (await ps.health()).items():
            report["health"][comp.value] = asdict(h)
        if live:
            t0 = time.perf_counter()
            try:
                res = await ps.planner.complete_json(SMOKE_SYSTEM, SMOKE_USER, SmokePlan)
                report["planner"] = {
                    "ok": True,
                    "model": res.model,
                    "attempts": res.attempts,
                    "value": res.value.model_dump(),
                    "latency_ms": round(res.usage.latency_ms, 1),
                    "tokens": [res.usage.input_tokens, res.usage.output_tokens],
                    "cost_usd": res.usage.cost_usd,
                }
            except ProviderError as e:
                report["planner"] = {
                    "ok": False,
                    "error": f"{e.kind}: {e.message}",
                    "ms": round((time.perf_counter() - t0) * 1000, 1),
                }
            report["selector"] = (
                await _try_decide(ps.selector)
                if ps.selector is not None
                else {"ok": True, "skipped": "no selector"}
            )
            report["second_opinion"] = await _try_decide(ps.second_opinion)
    finally:
        await ps.aclose()
    return report
