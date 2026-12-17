"""Which OpenRouter models can plan for VoxOS (ADR-0033): `python -m voxos_brain models`.

A plain GET of OpenRouter's public model list (no key, no prompt, nothing about the user), filtered to models
that support strict structured outputs (the planner's reply) and take images (the vision tier). Cached in
`<support>/catalog/openrouter_models.json` for a day so the list also works offline. The default planner is
not chosen here: that is the bake-off's job (`picks.py`).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

TTL_S = 24 * 3600


@dataclass(frozen=True)
class ModelInfo:
    id: str
    name: str
    structured: bool
    images: bool | None  # None: the list didn't say
    prompt_usd_per_mtok: float | None
    completion_usd_per_mtok: float | None
    context: int | None

    @property
    def why_not(self) -> str | None:
        """Why this entry can't be the planner, or None when it can."""
        if self.id.endswith(":batch"):
            return "is served by the asynchronous Batch API (minutes to hours)"
        if self.id.startswith("~"):
            return "is an alias that changes model by itself; pick the model it points to"
        if not self.structured:
            return "has no structured outputs"
        if self.images is False:
            return "doesn't take images"
        return None

    @property
    def can_plan(self) -> bool:
        return self.why_not is None


def _per_mtok(v: Any) -> float | None:
    """USD per million tokens; None when unknown or variable (routers list "-1")."""
    try:
        usd = float(v)
    except (TypeError, ValueError):
        return None
    return round(usd * 1_000_000, 4) if usd >= 0 else None


def parse(data: dict[str, Any]) -> list[ModelInfo]:
    out = []
    for m in data.get("data") or []:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        arch = m.get("architecture") or {}
        modalities = arch.get("input_modalities")
        pricing = m.get("pricing") or {}
        out.append(
            ModelInfo(
                id=str(m["id"]),
                name=str(m.get("name") or m["id"]),
                structured="structured_outputs" in (m.get("supported_parameters") or []),
                images=("image" in modalities) if isinstance(modalities, list) else None,
                prompt_usd_per_mtok=_per_mtok(pricing.get("prompt")),
                completion_usd_per_mtok=_per_mtok(pricing.get("completion")),
                context=int(m["context_length"]) if isinstance(m.get("context_length"), int) else None,
            )
        )
    return out


def load(
    home: Path,
    *,
    base_url: str = "https://openrouter.ai/api/v1",
    refresh: bool = False,
    timeout_s: float = 15,
) -> tuple[list[ModelInfo], str]:
    """The model list and where it came from ("network", "cache", or "cache (network failed: …)")."""
    cache = home / "catalog" / "openrouter_models.json"
    fresh = cache.exists() and time.time() - cache.stat().st_mtime < TTL_S
    if fresh and not refresh:
        return parse(json.loads(cache.read_text())), "cache"
    try:
        with httpx.Client(timeout=timeout_s) as client:  # its own client: no key or header rides along
            resp = client.get(f"{base_url.rstrip('/')}/models")
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        if cache.exists():
            return parse(json.loads(cache.read_text())), f"cache (network failed: {type(e).__name__})"
        raise
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data))
    return parse(data), "network"
