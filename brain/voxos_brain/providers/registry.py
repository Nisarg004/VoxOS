"""Builds the providers a task uses from config.toml (PRD §3.1-3.4, ADR-0007).

Hybrid and Cloud use the same providers today (OpenRouter planner/VLM, Laya selector); Cloud will add
the vision fallback in Phase 5. Built at a task boundary, so config and key changes apply to the next task.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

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
    selector: Selector | None  # None: no local decision model (Laya not installed or turned off)
    second_opinion: Selector
    # A decision-model version in shadow mode (ADR-0021): answers the same questions, logged, never acted on.
    shadow: Selector | None = None

    async def health(self) -> dict[ProviderComponent, Health]:
        comps: dict[ProviderComponent, StructuredLLM | Selector] = {
            ProviderComponent.planner: self.planner,
            ProviderComponent.vlm: self.vlm,
            ProviderComponent.second_opinion: self.second_opinion,
        }
        if self.selector is not None:
            comps[ProviderComponent.selector] = self.selector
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

    async def warm(self) -> None:
        """Warm every cloud client (ADR-0022): at session build and on push-to-talk down. Never raises."""
        llms: list[object] = [self.planner, self.vlm]
        if isinstance(self.second_opinion, LLMSelector):
            llms.append(self.second_opinion.llm)
        seen: set[int] = set()
        jobs = []
        for p in llms:
            warm = getattr(p, "warm", None)
            if warm is not None and id(p) not in seen:
                seen.add(id(p))
                jobs.append(warm())
        await asyncio.gather(*jobs, return_exceptions=True)

    async def aclose(self) -> None:
        seen: set[int] = set()
        closers: list[StructuredLLM | Selector] = [self.planner, self.vlm, self.second_opinion]
        if self.selector is not None:
            closers.append(self.selector)
        if self.shadow is not None:
            closers.append(self.shadow)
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


def laya_installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("laya") is not None


def build_selectors(cfg: Config, home: Path | None = None) -> tuple[Selector | None, Selector | None]:
    """The active decision-model version and the one in shadow, from `<home>/learning/models.json` (ADR-0021);
    without a registry, the shipped checkpoint with the original wording. (None, None) when there is no local
    decision model: `selector = "none"`, or `auto` without the laya extra (ADR-0033)."""
    choice = cfg.providers.selector
    if choice == "none" or (choice == "auto" and not laya_installed()):
        return None, None
    from voxos_brain.config import support_dir
    from voxos_brain.learning.models import ModelRegistry, VersionSelector

    reg = ModelRegistry.at(home or support_dir(), cfg.models.laya_checkpoint)
    base_name = f"laya:{cfg.models.laya_checkpoint}"

    def make(v: object) -> Selector:
        from voxos_brain.learning.models import Version

        assert isinstance(v, Version)
        inner = LayaSelector(v.checkpoint, device=cfg.laya.device, max_options=cfg.thresholds.max_candidates)
        return VersionSelector(inner, v, base_name=base_name)

    shadow = reg.shadow
    return make(reg.active), (make(shadow) if shadow is not None else None)


def build_providers(
    cfg: Config, secrets: SecretStore | None = None, *, home: Path | None = None
) -> ProviderSet:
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
    selector, shadow = build_selectors(cfg, home)
    second_llm = (
        planner if cfg.models.second_opinion == cfg.models.planner else llm(cfg.models.second_opinion)
    )
    second = LLMSelector(second_llm, max_options=max_opts)
    return ProviderSet(planner=planner, vlm=vlm, selector=selector, second_opinion=second, shadow=shadow)
