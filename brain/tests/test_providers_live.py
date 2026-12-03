"""Live provider contract checks (opt-in: VOXOS_LIVE_PROVIDERS=1, or `make test-providers`).

Spends a few cents of OpenRouter credit and loads the Laya checkpoint. Uses the real `.env` at the repo
root (the unit-test isolation in conftest is undone here on purpose).
"""

from __future__ import annotations

import os

import pytest

from voxos_brain.config import Config
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.laya_selector import LayaSelector
from voxos_brain.providers.llm_selector import LLMSelector
from voxos_brain.providers.openrouter import OpenRouterLLM
from voxos_brain.providers.secrets import OPENROUTER, REPO_ROOT, MemorySecrets, default_secrets
from voxos_brain.providers.smoke import SMOKE_QUESTIONS, SMOKE_STATE, SMOKE_SYSTEM, SMOKE_USER, SmokePlan

pytestmark = pytest.mark.skipif(
    os.environ.get("VOXOS_LIVE_PROVIDERS") != "1", reason="live providers are opt-in"
)


@pytest.fixture(autouse=True)
def real_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXOS_ENV_FILE", str(REPO_ROOT / ".env"))


def _llm(model: str) -> OpenRouterLLM:
    secrets = default_secrets()
    if not secrets.get(OPENROUTER):
        pytest.skip("OPENROUTER_API_KEY is not set in .env")
    return OpenRouterLLM(model, secrets)


@pytest.mark.parametrize("model", [Config().models.planner, Config().models.second_opinion])
async def test_openrouter_structured_output_live(model: str) -> None:
    llm = _llm(model)
    try:
        assert (await llm.health()).ok
        res = await llm.complete_json(SMOKE_SYSTEM, SMOKE_USER, SmokePlan)
        assert isinstance(res.value, SmokePlan) and res.value.steps
        assert res.usage.input_tokens > 0 and res.usage.cost_usd is not None
    finally:
        await llm.aclose()


async def test_second_opinion_selector_live() -> None:
    llm = _llm(Config().models.second_opinion)
    try:
        res = await LLMSelector(llm).decide(SMOKE_STATE, SMOKE_QUESTIONS)
        assert res.answers["target"].choice == "c1"
    finally:
        await llm.aclose()


async def test_bad_key_is_auth_error_live() -> None:
    llm = OpenRouterLLM(Config().models.planner, MemorySecrets({OPENROUTER: "sk-or-v1-" + "0" * 64}))
    try:
        with pytest.raises(ProviderError) as ei:
            await llm.complete_json(SMOKE_SYSTEM, SMOKE_USER, SmokePlan)
        assert ei.value.kind == ErrorKind.auth
    finally:
        await llm.aclose()


async def test_laya_live() -> None:
    pytest.importorskip("laya")
    sel = LayaSelector(Config().models.laya_checkpoint)
    await sel.preload()
    res = await sel.decide(SMOKE_STATE, SMOKE_QUESTIONS)
    d = res.answers["target"]
    assert d.choice == "c1" and d.probabilities and abs(sum(d.probabilities.values()) - 1) < 0.01
