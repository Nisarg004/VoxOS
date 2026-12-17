"""Provider contract tests (S5 exit criterion). No network, no model: HTTP is mocked with
httpx.MockTransport and Laya with a fake agent that returns the answer shape measured on the real
checkpoint (docs/DEPENDENCIES.md). Live checks are in test_providers_live.py (opt-in)."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from voxos_brain.config import Config, Providers
from voxos_brain.providers import laya_selector
from voxos_brain.providers.base import (
    Decision,
    DecisionResult,
    Health,
    Image,
    LLMResult,
    Location,
    Option,
    Question,
    Selector,
    Usage,
    option_labels,
)
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.laya_selector import LayaSelector, parse_answer
from voxos_brain.providers.llm_selector import LLMSelector
from voxos_brain.providers.openrouter import OpenRouterLLM, strict_schema
from voxos_brain.providers.registry import build_providers
from voxos_brain.providers.secrets import OPENROUTER, SARVAM, KeychainSecrets, MemorySecrets
from voxos_brain.schemas.generated.ipc.provider_status import ProviderComponent

KEY = "sk-or-v1-" + "0" * 64
SECRETS = MemorySecrets({OPENROUTER: KEY})


def opts(*labels: str) -> tuple[Option, ...]:
    return tuple(Option(id=f"c{i}", label=lbl) for i, lbl in enumerate(labels, 1))


TARGET = Question(
    type="choice", instructions="Which element saves the document?", options=opts("Save", "Delete", "Name")
)
RISK = Question(type="score", instructions="How risky is this?", levels=("low", "medium", "high"))
DONE = Question(type="noul", instructions="Is the document already saved?")
QUESTIONS = {"target": TARGET, "risk": RISK, "done": DONE}


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str
    steps: list[str]
    note: str | None = None


# ---------------------------------------------------------------- question / option model


def test_question_shapes_are_validated() -> None:
    with pytest.raises(ValueError):
        Question(type="choice", instructions="x", options=opts("only one"))
    with pytest.raises(ValueError):
        Question(type="noul", instructions="x", options=opts("a", "b"))
    with pytest.raises(ValueError):
        Question(type="score", instructions="x", levels=("one",))
    with pytest.raises(ValueError):
        Question(
            type="choice", instructions="x", options=(Option(id="a", label="A"), Option(id="a", label="B"))
        )


def test_duplicate_labels_get_unique_suffixes() -> None:
    q = Question(type="choice", instructions="x", options=opts("Save", "Save", "Cancel"))
    assert option_labels(q) == {"c1": "Save #1", "c2": "Save #2", "c3": "Cancel"}
    q2 = Question(type="choice", instructions="x", options=opts("Save", "Save", "Save #2"))
    labels = option_labels(q2)
    assert len(set(labels.values())) == 3 and labels["c3"] == "Save #2 [c3]"


def test_margin() -> None:
    d = Decision("choice", "t", choice="c1", probabilities={"c1": 0.7, "c2": 0.2, "c3": 0.1})
    assert d.margin() == pytest.approx(0.5)
    assert Decision("choice", "t", choice="c1").margin() is None


# ---------------------------------------------------------------- secrets


def _fake_security(tmp_path: Path, body: str) -> str:
    p = tmp_path / "security"
    p.write_text(f"#!/bin/sh\n{body}\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


def test_keychain_reads_value_and_passes_service_and_account(tmp_path: Path) -> None:
    binary = _fake_security(tmp_path, 'echo "$2|$3|$4|$5|$6"; echo "secret-value"')
    out = KeychainSecrets(binary=binary).get(OPENROUTER)
    assert out == f"-s|com.voxos.app|-a|{OPENROUTER}|-w\nsecret-value"


def test_keychain_missing_item_is_none(tmp_path: Path) -> None:
    assert KeychainSecrets(binary=_fake_security(tmp_path, "exit 44")).get(OPENROUTER) is None


def test_keychain_failure_never_contains_secret(tmp_path: Path) -> None:
    from voxos_brain.providers.secrets import KeychainError

    with pytest.raises(KeychainError) as ei:
        KeychainSecrets(binary=_fake_security(tmp_path, "echo hunter2-secret; exit 51")).get(OPENROUTER)
    assert "hunter2" not in str(ei.value)


def test_env_file_parsing() -> None:
    from voxos_brain.providers.secrets import parse_env_file

    text = (
        "# keys\n\nOPENROUTER_API_KEY=sk-or-v1-abc\nexport OTHER_KEY = 'other key'\n"
        'SARVAM_API_KEY="sv" \nEMPTY=\nNOTE=value # comment\nbroken line\n'
    )
    assert parse_env_file(text) == {
        "OPENROUTER_API_KEY": "sk-or-v1-abc",
        "OTHER_KEY": "other key",
        "SARVAM_API_KEY": "sv",
        "EMPTY": "",
        "NOTE": "value",
    }


def test_env_file_store_and_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from voxos_brain.providers.secrets import (
        ChainSecrets,
        EnvFileSecrets,
        ProcessEnvSecrets,
        default_secrets,
    )

    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=from-file\nSARVAM_API_KEY=\n")
    env.chmod(0o600)
    store = EnvFileSecrets(env)
    assert store.get(OPENROUTER) == "from-file"
    assert store.get(SARVAM) is None and not store.world_readable()  # empty value = not set
    assert EnvFileSecrets(tmp_path / "missing.env").get(OPENROUTER) is None
    # The process environment wins over the file; the file is never exported into os.environ.
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env")
    chain = ChainSecrets(ProcessEnvSecrets(), store, MemorySecrets({SARVAM: "from-keychain"}))
    assert chain.get(OPENROUTER) == "from-env" and chain.get(SARVAM) == "from-keychain"
    monkeypatch.delenv("OPENROUTER_API_KEY")
    monkeypatch.setenv("VOXOS_ENV_FILE", str(env))
    import os

    assert default_secrets().get(OPENROUTER) == "from-file" and "OPENROUTER_API_KEY" not in os.environ


# ---------------------------------------------------------------- OpenRouter


def test_strict_schema_closes_every_object() -> None:
    class Inner(BaseModel):
        a: int
        b: str = "x"

    class Outer(BaseModel):
        inner: Inner
        items: list[Inner]
        maybe: str | None = None

    s = strict_schema(Outer)
    assert s["additionalProperties"] is False and set(s["required"]) == {"inner", "items", "maybe"}
    inner = s["$defs"]["Inner"]
    assert inner["additionalProperties"] is False and set(inner["required"]) == {"a", "b"}
    assert "default" not in json.dumps(s)


def chat_reply(content: str, *, cost: float = 0.0012, finish: str = "stop") -> dict[str, Any]:
    return {
        "id": "gen-1",
        "model": "anthropic/claude-sonnet-5.5",
        "choices": [
            {"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content}}
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120, "cost": cost},
    }


# supported_parameters as OpenRouter listed them on 2026-12-04 (Sonnet 5.5 has no temperature).
SONNET_PARAMS = [
    "include_reasoning", "max_completion_tokens", "max_tokens", "reasoning", "reasoning_effort",
    "response_format", "stop", "structured_outputs", "tool_choice", "tools", "verbosity",
]  # fmt: skip
MODELS = {
    "data": [
        {"id": "anthropic/claude-sonnet-5.5", "supported_parameters": SONNET_PARAMS},
        {
            "id": "typesafe/jev-router",
            "supported_parameters": ["response_format", "structured_outputs", "temperature"],
        },
        {"id": "plain/chat-only", "supported_parameters": ["temperature", "max_tokens"]},
    ]
}


class Recorder:
    """Mock OpenRouter. GET /models is answered from MODELS and not recorded."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.model_list_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            self.model_list_calls += 1
            return httpx.Response(200, json=MODELS)
        self.requests.append(request)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def body(self, i: int = -1) -> dict[str, Any]:
        out: dict[str, Any] = json.loads(self.requests[i].content)
        return out


def orl(
    rec: Recorder, secrets: MemorySecrets = SECRETS, model: str = "anthropic/claude-sonnet-5.5", **kw: Any
) -> OpenRouterLLM:
    return OpenRouterLLM(model, secrets, transport=httpx.MockTransport(rec), **kw)


GOOD = json.dumps({"goal": "save", "steps": ["press Save"], "note": None})


async def test_openrouter_request_shape_and_result() -> None:
    rec = Recorder(httpx.Response(200, json=chat_reply(GOOD)))
    llm = orl(rec)
    res = await llm.complete_json("sys", "user mail me at a.b@example.com", PlanOut)
    req = rec.requests[0]
    assert req.url == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = rec.body()
    assert body["model"] == "anthropic/claude-sonnet-5.5"
    assert "temperature" not in body  # Sonnet 5.5 on OpenRouter does not take it (require_parameters)
    rf = body["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert (
        rf["json_schema"]["name"] == "PlanOut"
        and rf["json_schema"]["schema"]["additionalProperties"] is False
    )
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    # PII never leaves the Mac (PRD §8).
    assert "a.b@example.com" not in req.content.decode() and "[EMAIL]" in body["messages"][1]["content"]
    assert res.value == PlanOut(goal="save", steps=["press Save"])
    assert res.attempts == 1 and res.model == "anthropic/claude-sonnet-5.5"
    assert (res.usage.input_tokens, res.usage.output_tokens, res.usage.cost_usd) == (100, 20, 0.0012)
    await llm.aclose()


async def test_openrouter_temperature_only_where_supported() -> None:
    rec = Recorder(httpx.Response(200, json=chat_reply(GOOD)), httpx.Response(200, json=chat_reply(GOOD)))
    llm = orl(rec, model="typesafe/jev-router")
    await llm.complete_json("s", "u", PlanOut)
    await llm.complete_json("s", "u", PlanOut)
    assert rec.body(0)["temperature"] == 0 and rec.model_list_calls == 1  # cached


async def test_openrouter_refuses_models_without_structured_outputs() -> None:
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        await orl(rec, model="plain/chat-only").complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.unsupported and rec.requests == []
    with pytest.raises(ProviderError) as ei:
        await orl(Recorder(), model="nobody/no-such-model").complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.bad_request
    h = await orl(Recorder(httpx.Response(200, json={"data": {}})), model="plain/chat-only").health()
    assert not h.ok and h.detail.startswith("unsupported")


async def test_openrouter_zdr_and_images() -> None:
    rec = Recorder(httpx.Response(200, json=chat_reply(GOOD)))
    llm = orl(rec, zdr=True, data_collection="allow")
    await llm.complete_json("s", "look", PlanOut, images=[Image(data=b"\x89PNG")])
    body = rec.body()
    assert body["provider"] == {"require_parameters": True, "data_collection": "allow", "zdr": True}
    parts = body["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "look"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


async def test_openrouter_repairs_invalid_output_once() -> None:
    rec = Recorder(
        httpx.Response(200, json=chat_reply('{"goal": "save"}', cost=0.001)),
        httpx.Response(200, json=chat_reply(GOOD, cost=0.002)),
    )
    res = await orl(rec).complete_json("s", "u", PlanOut)
    assert res.attempts == 2 and res.usage.cost_usd == pytest.approx(0.003)
    repair = rec.body(1)["messages"]
    assert repair[2] == {"role": "assistant", "content": '{"goal": "save"}'}
    assert repair[3]["role"] == "user" and "invalid" in repair[3]["content"]


async def test_openrouter_fails_safe_after_second_invalid_output() -> None:
    rec = Recorder(
        httpx.Response(200, json=chat_reply("not json")),
        httpx.Response(200, json=chat_reply('{"steps": 3}')),
    )
    with pytest.raises(ProviderError) as ei:
        await orl(rec).complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.invalid_output and not ei.value.retryable


async def test_openrouter_truncated_reply_is_invalid() -> None:
    rec = Recorder(
        httpx.Response(200, json=chat_reply(GOOD, finish="length")),
        httpx.Response(200, json=chat_reply(GOOD, finish="length")),
    )
    with pytest.raises(ProviderError) as ei:
        await orl(rec).complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.invalid_output


@pytest.mark.parametrize(
    ("status", "body", "headers", "kind"),
    [
        (401, {"error": {"code": 401, "message": "Invalid API key"}}, {}, ErrorKind.auth),
        (402, {"error": {"code": 402, "message": "Insufficient credits"}}, {}, ErrorKind.quota),
        (
            403,
            {
                "error": {
                    "code": 403,
                    "message": "budget",
                    "metadata": {"limit_source": "openrouter_key_limit"},
                }
            },
            {},
            ErrorKind.quota,
        ),
        (
            429,
            {"error": {"code": 429, "message": "Rate limit exceeded"}},
            {"retry-after": "2"},
            ErrorKind.rate_limit,
        ),
        (400, {"error": {"code": 400, "message": "bad schema"}}, {}, ErrorKind.bad_request),
        (502, {"error": {"code": 502, "message": "Provider returned error"}}, {}, ErrorKind.unavailable),
        (524, {"error": {"code": 524, "message": "Request timed out"}}, {}, ErrorKind.unavailable),
    ],
)
async def test_openrouter_error_mapping(
    status: int, body: dict[str, Any], headers: dict[str, str], kind: ErrorKind
) -> None:
    rec = Recorder(httpx.Response(status, json=body, headers=headers))
    with pytest.raises(ProviderError) as ei:
        await orl(rec).complete_json("s", "u", PlanOut)
    assert ei.value.kind == kind and ei.value.status == status
    if status == 429:
        assert ei.value.retry_after_s == 2.0 and ei.value.retryable
    assert KEY not in str(ei.value)


async def test_openrouter_timeout_and_network_errors() -> None:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    for exc, kind in [
        (httpx.ReadTimeout("slow", request=req), ErrorKind.timeout),
        (httpx.ConnectError("down", request=req), ErrorKind.unavailable),
    ]:
        with pytest.raises(ProviderError) as ei:
            await orl(Recorder(exc)).complete_json("s", "u", PlanOut)
        assert ei.value.kind == kind and ei.value.retryable


async def test_openrouter_error_inside_200() -> None:
    rec = Recorder(httpx.Response(200, json={"error": {"code": 502, "message": "upstream died"}}))
    with pytest.raises(ProviderError) as ei:
        await orl(rec).complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.unavailable


async def test_openrouter_missing_key_sends_nothing() -> None:
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        await orl(rec, secrets=MemorySecrets()).complete_json("s", "u", PlanOut)
    assert ei.value.kind == ErrorKind.missing_key and rec.requests == []


async def test_openrouter_health() -> None:
    ok = Recorder(httpx.Response(200, json={"data": {"label": "k", "limit_remaining": 4.5}}))
    h = await orl(ok).health()
    assert h.ok and "4.5" in h.detail and ok.requests[0].url.path == "/api/v1/key"
    spent = await orl(Recorder(httpx.Response(200, json={"data": {"limit_remaining": 0}}))).health()
    assert not spent.ok and "quota" in spent.detail
    bad = await orl(Recorder(httpx.Response(401, json={"error": {"code": 401, "message": "nope"}}))).health()
    assert not bad.ok and bad.detail.startswith("auth")
    missing = await orl(Recorder(), secrets=MemorySecrets()).health()
    assert not missing.ok and missing.detail.startswith("missing_key")


# ---------------------------------------------------------------- selectors


class FakeLLM:
    """A StructuredLLM that answers with a fixed dict (validated against the requested model)."""

    location: Location = "cloud"
    name = "fake-llm"

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, type[BaseModel]]] = []

    async def complete_json(self, system: str, user: str, output: Any, **_: Any) -> LLMResult[Any]:
        self.calls.append((system, user, output))
        return LLMResult(output.model_validate(self.answer), Usage(10, 5, 0.0001, 3.0), "fake", 1)

    async def health(self) -> Health:
        return Health(self.name, "cloud", True)

    async def aclose(self) -> None:
        return None


# The answer shape laya-multilingual returned on this Mac (S5 probe), keyed by option labels.
LAYA_OUT = {
    "model": "laya-rl-agent",
    "answers": {
        "target": {
            "type": "choice",
            "choice": "Save",
            "probabilities": {"Save": 0.93, "Delete": 0.04, "Name": 0.03},
            "confidence": 0.7,
            "answer_confidence": 0.93,
        },
        "risk": {
            "type": "score",
            "score": 0.978,
            "legend": {"0": "low", "1": "medium", "2": "high"},
            "probabilities": {"0": 0.12, "1": 0.78, "2": 0.10},
            "answer_confidence": 0.78,
        },
        "done": {"type": "noul", "noul": 0.12, "confidence": 0.88, "answer_confidence": 0.88},
    },
    "usage": {"input_tokens": 178, "output_tokens": 0},
}


class FakeLayaAgent:
    def __init__(self, out: dict[str, Any]) -> None:
        self.out = out
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def predict(self, state: str, questions: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((state, questions))
        return self.out


def fake_laya(monkeypatch: pytest.MonkeyPatch, out: dict[str, Any] = LAYA_OUT) -> FakeLayaAgent:
    agent = FakeLayaAgent(out)
    monkeypatch.setattr(laya_selector, "_load_agent", lambda checkpoint, device: agent)
    return agent


async def _make(kind: str, monkeypatch: pytest.MonkeyPatch) -> Selector:
    if kind == "llm":
        return LLMSelector(FakeLLM({"q0": "Save", "q1": 1, "q2": False}))
    fake_laya(monkeypatch)
    return LayaSelector("convaiinnovations/laya-multilingual")


@pytest.mark.parametrize("kind", ["llm", "laya"])
async def test_selector_contract(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every Selector: one answer per question, in option ids, probabilities well-formed."""
    sel = await _make(kind, monkeypatch)
    res = await sel.decide("Goal: save the document", QUESTIONS)
    assert isinstance(res, DecisionResult) and set(res.answers) == set(QUESTIONS)
    t, r, d = res.answers["target"], res.answers["risk"], res.answers["done"]
    assert t.type == "choice" and t.choice == "c1" and t.provider == sel.name
    assert r.type == "score" and r.score == 1
    assert d.type == "noul" and d.noul is not None and d.noul < 0.5
    for a in (t, r):
        if a.probabilities is not None:
            assert sum(a.probabilities.values()) == pytest.approx(1.0, abs=0.01)
    if t.probabilities is not None:
        assert set(t.probabilities) <= {o.id for o in TARGET.options}
    await sel.aclose()


@pytest.mark.parametrize("kind", ["llm", "laya"])
async def test_selector_refuses_more_than_max_options(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sel = await _make(kind, monkeypatch)
    big = Question(type="choice", instructions="pick", options=opts(*[f"opt {i}" for i in range(16)]))
    with pytest.raises(ProviderError) as ei:
        await sel.decide("s", {"q": big})
    assert ei.value.kind == ErrorKind.unsupported


async def test_llm_selector_schema_is_an_enum_of_labels() -> None:
    llm = FakeLLM({"q0": "Save", "q1": 2, "q2": True})
    res = await LLMSelector(llm).decide("Goal: save", QUESTIONS)
    _, user, model = llm.calls[0]
    schema = model.model_json_schema()
    assert schema["properties"]["q0"]["enum"] == ["Save", "Delete", "Name"]
    assert schema["properties"]["q1"]["enum"] == [0, 1, 2]
    assert schema["properties"]["q2"]["type"] == "boolean"
    assert "Goal: save" in user and "Which element saves the document?" in user
    assert res.answers["target"].probabilities is None  # agreement only, never a probability gate
    assert res.answers["done"].noul == 1.0 and res.answers["risk"].score == 2


async def test_llm_selector_rejects_values_outside_the_enum() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        await LLMSelector(FakeLLM({"q0": "Format disk", "q1": 0, "q2": True})).decide("s", QUESTIONS)


async def test_laya_payload_uses_labels_and_maps_back(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = fake_laya(monkeypatch)
    sel = LayaSelector("convaiinnovations/laya-multilingual")
    assert not sel.loaded
    res = await sel.decide("Goal: save", QUESTIONS)
    state, payload = agent.calls[0]
    assert state == "Goal: save"
    assert payload["target"] == {
        "type": "choice",
        "instructions": "Which element saves the document?",
        "criteria": {"Save": "Save", "Delete": "Delete", "Name": "Name"},
    }
    assert payload["risk"]["criteria"] == ["low", "medium", "high"] and "criteria" not in payload["done"]
    t = res.answers["target"]
    assert t.probabilities == {"c1": 0.93, "c2": 0.04, "c3": 0.03} and t.answer_confidence == 0.93
    assert t.margin() == pytest.approx(0.89)
    assert res.answers["risk"].score == 1 and res.answers["risk"].answer_confidence == 0.78
    assert res.usage.input_tokens == 178 and sel.loaded


def test_parse_answer_vega_fields_and_bad_choice() -> None:
    a = {
        "choice": "Delete",
        "probabilities": {"Save": 0.3, "Delete": 0.4, "Name": 0.3},
        "answer_confidence": 0.4,
        "prediction_set": ["Delete", "Save", "Name"],
        "abstain": True,
        "route": "review",
    }
    d = parse_answer("laya:vega", TARGET, a)
    assert d.choice == "c2" and d.prediction_set == ("c2", "c1", "c3") and d.abstain and d.route == "review"
    with pytest.raises(ProviderError) as ei:
        parse_answer("laya", TARGET, {"choice": "Format disk"})
    assert ei.value.kind == ErrorKind.invalid_output
    with pytest.raises(ProviderError):
        parse_answer("laya", DONE, {"noul": 1.5})
    with pytest.raises(ProviderError):
        parse_answer("laya", RISK, {"probabilities": {"7": 1.0}})


async def test_laya_not_installed_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(checkpoint: str, device: str) -> Any:
        raise ProviderError("laya", ErrorKind.not_installed, "no laya")

    monkeypatch.setattr(laya_selector, "_load_agent", boom)
    sel = LayaSelector("convaiinnovations/laya-multilingual")
    h = await sel.health()
    assert not h.ok and h.detail.startswith("not_installed") and h.location == "local"
    with pytest.raises(ProviderError):
        await sel.decide("s", {"target": TARGET})


async def test_laya_model_errors_become_provider_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def predict(self, state: str, questions: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("MPS backend out of memory")

    monkeypatch.setattr(laya_selector, "_load_agent", lambda c, d: Broken())
    with pytest.raises(ProviderError) as ei:
        await LayaSelector("x").decide("s", {"target": TARGET})
    assert ei.value.kind == ErrorKind.unavailable and "out of memory" in ei.value.message


# ---------------------------------------------------------------- registry


async def test_registry_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_laya(monkeypatch)
    ps = build_providers(Config(providers=Providers(selector="laya")), SECRETS)
    assert isinstance(ps.planner, OpenRouterLLM) and ps.planner.model == "anthropic/claude-sonnet-5.5"
    assert ps.vlm is ps.planner  # same model id ⇒ one client
    # The active decision-model version (ADR-0021): without a registry, the shipped checkpoint, same name.
    inner = getattr(ps.selector, "inner", None)
    assert isinstance(inner, LayaSelector) and inner.checkpoint == "convaiinnovations/laya-multilingual"
    assert ps.selector is not None and ps.shadow is None
    assert ps.selector.name == "laya:convaiinnovations/laya-multilingual"
    assert isinstance(ps.second_opinion, LLMSelector)
    await ps.aclose()


async def test_registry_second_opinion_is_jev_router() -> None:
    ps = build_providers(Config(), SECRETS)
    assert isinstance(ps.second_opinion, LLMSelector)
    llm = ps.second_opinion.llm
    assert isinstance(llm, OpenRouterLLM) and llm.model == "typesafe/jev-router" and llm is not ps.planner
    same = build_providers(
        Config.model_validate({"models": {"second_opinion": "anthropic/claude-sonnet-5.5"}}), SECRETS
    )
    assert isinstance(same.second_opinion, LLMSelector) and same.second_opinion.llm is same.planner


async def test_registry_status_message(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_laya(monkeypatch)
    ps = build_providers(
        Config(providers=Providers(selector="laya")), MemorySecrets()
    )  # no keys: cloud parts unhealthy, Laya healthy
    status = await ps.status("hybrid")
    by = {c.component: c for c in status.components}
    assert set(by) == {
        ProviderComponent.planner,
        ProviderComponent.vlm,
        ProviderComponent.selector,
        ProviderComponent.second_opinion,
    }
    assert not by[ProviderComponent.planner].healthy and "missing_key" in (
        by[ProviderComponent.planner].detail or ""
    )
    assert by[ProviderComponent.selector].healthy and by[ProviderComponent.selector].location.value == "local"
    # Round-trips through the IPC codec like every other message.
    from voxos_brain.ipc.codec import decode, encode

    msg = decode(encode("provider.status", status.model_dump(mode="json", exclude_none=True)))
    assert msg.type == "provider.status"


# ---------------------------------------------------------------------- streamed structured output (ADR-0032)
def sse(*chunks: dict[str, Any] | str) -> httpx.Response:
    lines = [": OPENROUTER PROCESSING", ""]
    for c in chunks:
        lines += [c if isinstance(c, str) else "data: " + json.dumps(c), ""]
    return httpx.Response(
        200, content="\n".join(lines).encode(), headers={"content-type": "text/event-stream"}
    )


def delta(text: str, finish: str | None = None) -> dict[str, Any]:
    return {
        "model": "anthropic/claude-sonnet-5.5",
        "choices": [{"delta": {"content": text}, "finish_reason": finish}],
    }


async def test_stream_json_hands_over_every_delta_and_reads_usage_at_the_end() -> None:
    pieces = [GOOD[:7], GOOD[7:20], GOOD[20:]]
    usage = {"choices": [], "usage": {"prompt_tokens": 90, "completion_tokens": 30, "cost": 0.002,
                                      "prompt_tokens_details": {"cached_tokens": 80}}}  # fmt: skip
    rec = Recorder(sse(*(delta(p) for p in pieces[:-1]), delta(pieces[-1], "stop"), usage, "data: [DONE]"))
    seen: list[str] = []
    res = await orl(rec).stream_json("sys", "mail a.b@example.com", PlanOut, on_text=seen.append)
    assert seen == pieces and res.value.goal == "save"
    assert (res.usage.input_tokens, res.usage.output_tokens, res.usage.cost_usd) == (90, 30, 0.002)
    assert res.usage.cached_input_tokens == 80
    body = rec.body()
    assert body["stream"] is True and body["response_format"]["json_schema"]["strict"] is True
    assert "a.b@example.com" not in json.dumps(body), "the prompt is redacted like a normal call"


async def test_stream_json_errors_mid_stream_and_before_it() -> None:
    mid = Recorder(sse(delta(GOOD[:5]), {"error": {"code": 502, "message": "upstream died"}, "choices": []}))
    with pytest.raises(ProviderError) as e:
        await orl(mid).stream_json("s", "u", PlanOut, on_text=lambda _t: None)
    assert e.value.kind == ErrorKind.unavailable and "upstream died" in e.value.message
    before = Recorder(httpx.Response(402, json={"error": {"code": 402, "message": "no credit"}}))
    with pytest.raises(ProviderError) as e2:
        await orl(before).stream_json("s", "u", PlanOut, on_text=lambda _t: None)
    assert e2.value.kind == ErrorKind.quota


async def test_stream_json_cut_off_or_invalid_is_invalid_output() -> None:
    cut = Recorder(sse(delta(GOOD[:10], "length"), "data: [DONE]"))
    with pytest.raises(ProviderError) as e:
        await orl(cut).stream_json("s", "u", PlanOut, on_text=lambda _t: None)
    assert e.value.kind == ErrorKind.invalid_output


def test_sse_lines() -> None:
    from voxos_brain.providers.openrouter import DONE, parse_sse_line

    assert parse_sse_line(": OPENROUTER PROCESSING") is None and parse_sse_line("") is None
    assert parse_sse_line("event: x") is None and parse_sse_line("data: not json") is None
    assert parse_sse_line("data: [DONE]") is DONE
    assert parse_sse_line('data: {"a": 1}') == {"a": 1}
