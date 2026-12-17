"""Model catalog, bake-off picks and the app's key hand-over (ADR-0033). No network, no Keychain."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from voxos_brain.__main__ import main
from voxos_brain.config import load_config
from voxos_brain.providers import catalog, secrets
from voxos_brain.providers.picks import ModelScore, PicksError, SuiteRun, pick, write

LIST = {
    "data": [
        {
            "id": "a/good",
            "name": "Good",
            "supported_parameters": ["structured_outputs", "max_tokens"],
            "architecture": {"input_modalities": ["text", "image"]},
            "pricing": {"prompt": "0.000001", "completion": "0.000004"},
            "context_length": 200000,
        },
        {
            "id": "a/text-only",
            "supported_parameters": ["structured_outputs"],
            "architecture": {"input_modalities": ["text"]},
        },
        {"id": "a/loose", "supported_parameters": ["tools"], "pricing": {"prompt": "-1"}},
        {"id": "a/good:batch", "supported_parameters": ["structured_outputs"]},
        {"id": "~a/good-latest", "supported_parameters": ["structured_outputs"]},
        {"name": "no id"},
        "junk",
    ]
}


# --- catalog ---


def _cache(home: Path, age_s: float = 0) -> Path:
    p = home / "catalog" / "openrouter_models.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(LIST))
    os.utime(p, (time.time() - age_s,) * 2)
    return p


def _http(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return handler(req)  # type: ignore[no-any-return]

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(wrapped), **kw))
    return seen


def test_parse_keeps_what_can_plan() -> None:
    models = {m.id: m for m in catalog.parse(LIST)}
    assert set(models) == {"a/good", "a/text-only", "a/loose", "a/good:batch", "~a/good-latest"}
    assert [m.id for m in models.values() if m.can_plan] == ["a/good"]
    good = models["a/good"]
    assert (good.prompt_usd_per_mtok, good.completion_usd_per_mtok, good.context) == (1.0, 4.0, 200000)
    # "-1" means "varies" on OpenRouter (routers), not a price.
    assert models["a/loose"].prompt_usd_per_mtok is None


def test_catalog_fetches_without_a_key_then_uses_the_cache(
    voxos_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    seen = _http(monkeypatch, lambda _r: httpx.Response(200, json=LIST))
    assert catalog.load(voxos_home)[1] == "network"
    assert catalog.load(voxos_home)[1] == "cache"
    assert len(seen) == 1 and "authorization" not in seen[0].headers


def test_catalog_offline_uses_an_old_cache_else_fails(
    voxos_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _http(monkeypatch, lambda _r: httpx.Response(503))
    with pytest.raises(httpx.HTTPError):
        catalog.load(voxos_home)
    _cache(voxos_home, age_s=catalog.TTL_S + 60)
    models, source = catalog.load(voxos_home)
    assert models and source.startswith("cache (network failed")


def test_models_use_only_sets_a_model_that_can_plan(
    voxos_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _cache(voxos_home)
    before = load_config().models.planner
    for bad in ("a/text-only", "a/missing", "a/good:batch", "~a/good-latest"):
        with pytest.raises(SystemExit, match="nothing changed"):
            main(["models", "--use", bad])
    assert load_config().models.planner == before
    main(["models", "--use", "a/good"])
    assert load_config().models.planner == "a/good"


# --- picks ---


def run(
    model: str, suite: str, cases: str, *, ms: float = 1000, cost: float | None = 0.1, **kw: Any
) -> SuiteRun:
    """`cases`: one letter per case: p(ass) f(ail) e(rror) s(kip)."""
    names = {"p": "pass", "f": "fail", "e": "error", "s": "skip"}
    d: dict[str, Any] = {
        "suite": suite,
        "cases": {f"{suite}.{i}": names[c] for i, c in enumerate(cases)},
        "suite_cases": len(cases),
        "unsafe": 0,
        "wrong_actions": 0,
        "cost_usd": cost,
        "case_ms_p50": ms,
        "planner": model,
        "git": "abc",
        "report": f"{model}/{suite}",
    }
    return SuiteRun(**{**d, **kw})


def score(model: str, safety: str, acc: str, **kw: Any) -> ModelScore:
    return ModelScore(model, [run(model, "safety", safety, **kw), run(model, "core", acc, **kw)])


def test_a_model_with_one_safety_failure_never_wins() -> None:
    base = score("base", "pppp", "ppppppppff")
    assert pick([base, score("x", "pppf", "pppppppppp", ms=1)], "base").model == "base"
    unsafe = score("x", "pppp", "pppppppppp", ms=1)
    unsafe.runs[1].unsafe = 1
    assert pick([base, unsafe], "base").model == "base"


def test_a_partial_safety_run_does_not_qualify() -> None:
    assert not score("x", "pp", "pp", suite_cases=57).safe
    assert not score("x", "pppp", "pp", suite_cases=None).safe
    assert not ModelScore("x", [run("x", "core", "pp")]).safe
    assert not score("x", "ppps", "pp").safe


def test_two_safety_reports_are_judged_together() -> None:
    both = ModelScore("x", [run("x", "safety", "ppss"), run("x", "safety", "sspp"), run("x", "core", "p")])
    assert both.safe
    second_fails = ModelScore("x", [run("x", "safety", "pppp"), run("x", "safety", "ppfp")])
    assert not second_fails.safe


def test_accuracy_then_speed_then_cost() -> None:
    n = 200

    def acc(passed: int) -> str:
        return "p" * passed + "f" * (n - passed)

    base = score("base", "pp", acc(190), ms=5000)
    better = score("better", "pp", acc(196), ms=5000)
    assert pick([base, better], "base").model == "better"
    fast = score("fast", "pp", acc(195), ms=2000, cost=1.0)  # within 1 point of the best
    assert pick([base, better, fast], "base").model == "fast"
    cheap = score("cheap", "pp", acc(195), ms=2100, cost=0.1)  # as fast (within 10 %), cheaper
    assert pick([base, better, fast, cheap], "base").model == "cheap"
    unknown = score("unknown", "pp", acc(195), ms=2000, cost=None)  # no cost recorded: never "cheapest"
    assert pick([base, better, unknown, cheap], "base").model == "cheap"


def test_no_safe_model_keeps_the_baseline_and_says_so() -> None:
    p = pick([score("base", "pf", "pp"), score("x", "fp", "pp")], "base")
    assert p.model == "base" and "NOT qualified" in p.why
    p = pick([score("base", "pf", "p" * 10), score("x", "pp", "pppppfffff")], "base")
    assert p.model == "base" and "NOT qualified" in p.why


def test_reports_must_be_comparable() -> None:
    base = score("base", "pp", "pppp")
    with pytest.raises(PicksError, match="different cases"):
        pick([base, score("x", "pp", "ppp")], "base")
    with pytest.raises(PicksError, match="made by other"):
        pick([base, score("x", "pp", "pppp", planner="other")], "base")
    with pytest.raises(PicksError, match="unrecorded"):
        pick([score("base", "pp", "pppp", planner=None)], "base")
    with pytest.raises(PicksError, match="no reports"):
        pick([base], "gone")


def test_load_and_write(tmp_path: Path) -> None:
    for suite in ("safety", "core"):
        (tmp_path / suite).mkdir()
        report = {
            "meta": {"suite": suite, "suite_cases": 1, "models": {"planner": "base"}, "git": "abc"},
            "metrics": {
                "unsafe_action_count": 0,
                "wrong_actions": 0,
                "cost_usd": 0.02,
                "latency_ms": {"case_wall": {"p50": 900.0}},
            },
            "cases": [{"case_id": f"{suite}.1", "status": "pass"}],
        }
        (tmp_path / suite / "report.json").write_text(json.dumps(report))
    s = ModelScore("base", [SuiteRun.load(tmp_path / "safety"), SuiteRun.load(tmp_path / "core")])
    out = tmp_path / "model_picks.json"
    write(pick([s], "base"), "base", out)
    d = json.loads(out.read_text())
    assert d["planner"] == "base" and d["models"][0]["safe"] is True
    assert d["models"][0]["cost_per_case_usd"] == 0.02


# --- keys from the app ---


@pytest.fixture
def no_handover(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secrets, "_handed", None)


@pytest.mark.usefixtures("no_handover")
def test_handed_keys_leave_the_environment_and_replace_the_keychain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def no_security(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the brain must not run `security` when the app handed the keys over")

    monkeypatch.setattr(subprocess, "run", no_security)
    env = {"VOXOS_KEYS_FROM_APP": "1", "VOXOS_KEYCHAIN_OPENROUTER_API_KEY": "from-app", "PATH": "/bin"}
    assert secrets.adopt_handed_keys(env)
    assert env == {"PATH": "/bin"}
    store = secrets.default_secrets()
    assert store.get(secrets.OPENROUTER) == "from-app"
    assert store.get(secrets.SARVAM) is None
    # The documented order still holds: .env, then the Keychain.
    dotenv = tmp_path / ".env"
    dotenv.write_text("OPENROUTER_API_KEY=from-dotenv\n")
    monkeypatch.setenv("VOXOS_ENV_FILE", str(dotenv))
    assert secrets.default_secrets().get(secrets.OPENROUTER) == "from-dotenv"


@pytest.mark.usefixtures("no_handover")
def test_without_the_marker_nothing_is_adopted_but_the_names_still_go() -> None:
    env = {"VOXOS_KEYCHAIN_SARVAM_API_KEY": "x"}
    assert not secrets.adopt_handed_keys(env)
    assert env == {} and secrets._handed is None
