from __future__ import annotations

import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from voxos_brain.config import Config, config_path, load_config


def test_default_config_written_0600(voxos_home: Path) -> None:
    cfg = load_config()
    assert cfg == Config()
    p = config_path()
    assert p.parent == voxos_home
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert stat.S_IMODE(voxos_home.stat().st_mode) == 0o700


def test_safety_defaults_match_prd() -> None:
    cfg = Config()
    assert cfg.mode == "hybrid"
    assert cfg.flags.speculative_execution is False and cfg.flags.wake_word is False
    assert (cfg.thresholds.act_direct_p, cfg.thresholds.act_direct_margin) == (0.90, 0.25)
    assert cfg.thresholds.act_verified_p == 0.75 and cfg.thresholds.ambiguity_gap == 0.05
    assert cfg.thresholds.max_candidates == 15
    assert cfg.budgets.max_steps == 60 and cfg.budgets.wall_time_s == 600
    assert cfg.timeouts.preview_ms == 250 and cfg.timeouts.settle_quiet_ms == 150


def test_partial_override_merges(voxos_home: Path) -> None:
    load_config()
    config_path().write_text('mode = "cloud"\n[openrouter]\nzdr = true\n')
    cfg = load_config()
    assert cfg.mode == "cloud" and cfg.openrouter.zdr is True
    assert cfg.openrouter.data_collection == "deny"


def test_provider_defaults_adr_0007_0033() -> None:
    cfg = Config()
    # ADR-0033: Laya is an optional extra; `auto` uses it when installed.
    assert (cfg.providers.planner, cfg.providers.vlm, cfg.providers.selector) == (
        "openrouter",
        "openrouter",
        "auto",
    )
    assert cfg.providers.second_opinion == "openrouter" and cfg.models.second_opinion == "typesafe/jev-router"
    assert cfg.models.planner == "anthropic/claude-sonnet-5.5"
    assert cfg.models.laya_checkpoint == "convaiinnovations/laya-multilingual"
    assert cfg.openrouter.data_collection == "deny" and cfg.laya.preload is True


def test_local_mode_is_gone(voxos_home: Path) -> None:
    load_config()
    config_path().write_text('mode = "local"\n')
    with pytest.raises(ValidationError):
        load_config()


def test_config_written_by_s1_to_s4_still_loads(voxos_home: Path) -> None:
    """The default config.toml older builds wrote (Ollama keys, anthropic names) must still load."""
    config_path().write_text(
        'mode = "hybrid"\n'
        '[providers]\nstt = "sarvam"\ntts = "sarvam"\nplanner = "anthropic"\nselector = "laya"\n'
        'vlm = "anthropic"\nembeddings = "ollama"\njev_enabled = false\n'
        '[models]\nanthropic_planner = "claude-sonnet-5-5"\nanthropic_vlm = "claude-sonnet-5-5"\n'
        'ollama_planner = ""\nollama_vlm = ""\nollama_embeddings = ""\nlaya_checkpoint = ""\n'
        'sarvam_stt = ""\nsarvam_tts = ""\nwhisperkit = ""\n'
        '[ollama]\nhost = "http://localhost:11434"\nnum_ctx = 8192\nkeep_alive = "30m"\n'
    )
    cfg = load_config()
    assert cfg.providers.planner == "openrouter" and cfg.models.planner == "anthropic/claude-sonnet-5.5"
    # "" meant "not chosen yet": today's verified default applies.
    assert cfg.models.laya_checkpoint == "convaiinnovations/laya-multilingual"


def test_unknown_key_is_an_error(voxos_home: Path) -> None:
    load_config()
    config_path().write_text("[flags]\nspeculative_exection = true\n")
    with pytest.raises(ValidationError):
        load_config()


def test_preview_time_never_zero(voxos_home: Path) -> None:
    load_config()
    config_path().write_text("[timeouts]\npreview_ms = 0\n")
    with pytest.raises(ValidationError):
        load_config()
