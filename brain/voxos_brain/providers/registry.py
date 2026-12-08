"""Builds the providers a task uses from config.toml (PRD §3.1-3.4, ADR-0007).

Hybrid and Cloud use the same providers today (OpenRouter planner/VLM, Laya selector); Cloud will add
the vision fallback in Phase 5. Built at a task boundary, so config and key changes apply to the next task.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from voxos_brain.config import Config
from voxos_brain.providers.base import Health, Selector, StructuredLLM
from voxos_brain.providers.laya_selector import LayaSelector
from voxos_brain.providers.llm_selector import LLMSelector
from voxos_brain.providers.openrouter import OpenRouterLLM
from voxos_brain.providers.secrets import SecretStore, default_secrets
from voxos_brain.schemas.generated.ipc.provider_status import (
    ProviderComponent,
    ProviderComponentStatus,
    ProviderLocation,
    ProviderStatus,
)


@dataclass
class ProviderSet:
    planner: StructuredLLM
    vlm: StructuredLLM
    selector: Selector
    second_opinion: Selector

    async def health(self) -> dict[ProviderComponent, Health]:
        comps: dict[ProviderComponent, StructuredLLM | Selector] = {
            ProviderComponent.planner: self.planner,
            ProviderComponent.vlm: self.vlm,
            ProviderComponent.selector: self.selector,
            ProviderComponent.second_opinion: self.second_opinion,
        }
        results = await asyncio.gather(*(c.health() for c in comps.values()))
        return dict(zip(comps, results, strict=True))

    async def status(self, mode: str) -> ProviderStatus:
        from voxos_brain.schemas.generated.common import BrainMode

        h = await self.health()
        return ProviderStatus(
            mode=BrainMode(mode),
            components=[
                ProviderComponentStatus(
                    component=comp,
                    provider=r.provider,
                    location=ProviderLocation(r.location),
                    healthy=r.ok,
                    fallback_active=False,
                    detail=r.detail or None,
                )
                for comp, r in h.items()
            ],
        )

    async def aclose(self) -> None:
        seen: set[int] = set()
        closers: list[StructuredLLM | Selector] = [self.planner, self.vlm, self.selector, self.second_opinion]
        if isinstance(self.second_opinion, LLMSelector):
            closers.append(self.second_opinion.llm)
        for p in closers:
            if id(p) not in seen:
                seen.add(id(p))
                await p.aclose()


def build_vlm(cfg: Config, secrets: SecretStore | None = None) -> OpenRouterLLM:
    """The VLM alone (vision tier without the rest of the providers, e.g. the scripted executor)."""
    orc = cfg.openrouter
    return OpenRouterLLM(
        cfg.models.vlm,
        secrets or default_secrets(),
        base_url=orc.base_url,
        data_collection=orc.data_collection,
        zdr=orc.zdr,
        max_output_tokens=orc.max_output_tokens,
        timeout_s=cfg.timeouts.cloud_request_s,
    )


def build_providers(cfg: Config, secrets: SecretStore | None = None) -> ProviderSet:
    secrets = secrets or default_secrets()
    orc = cfg.openrouter

    def llm(model: str) -> OpenRouterLLM:
        return OpenRouterLLM(
            model,
            secrets,
            base_url=orc.base_url,
            data_collection=orc.data_collection,
            zdr=orc.zdr,
            max_output_tokens=orc.max_output_tokens,
            timeout_s=cfg.timeouts.cloud_request_s,
        )

    planner = llm(cfg.models.planner)
    vlm = planner if cfg.models.vlm == cfg.models.planner else llm(cfg.models.vlm)
    max_opts = cfg.thresholds.max_candidates
    selector = LayaSelector(cfg.models.laya_checkpoint, device=cfg.laya.device, max_options=max_opts)
    second_llm = (
        planner if cfg.models.second_opinion == cfg.models.planner else llm(cfg.models.second_opinion)
    )
    second = LLMSelector(second_llm, max_options=max_opts)
    return ProviderSet(planner=planner, vlm=vlm, selector=selector, second_opinion=second)
