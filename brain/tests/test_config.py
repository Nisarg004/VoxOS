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
    config_path().write_text('mode = "local"\n[ollama]\nnum_ctx = 16384\n')
    cfg = load_config()
    assert cfg.mode == "local" and cfg.ollama.num_ctx == 16384
    assert cfg.ollama.keep_alive == "30m"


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
