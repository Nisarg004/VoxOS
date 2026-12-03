"""Paths and config.toml (PRD §3.4). All model IDs, thresholds, timeouts and flags live here.

Values left as "" are deliberately unset until verified against current provider docs (docs/DEPENDENCIES.md).
Changes apply at the next task boundary (callers re-load between tasks).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["hybrid", "cloud", "local"]


def support_dir() -> Path:
    """$VOXOS_HOME, else ~/Library/Application Support/VoxOS. Created with mode 0700."""
    env = os.environ.get("VOXOS_HOME")
    path = Path(env) if env else Path.home() / "Library" / "Application Support" / "VoxOS"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def logs_dir() -> Path:
    env = os.environ.get("VOXOS_HOME")
    path = Path(env) / "logs" if env else Path.home() / "Library" / "Logs" / "VoxOS"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Providers(_Section):
    stt: Literal["sarvam", "whisperkit"] = "sarvam"
    tts: Literal["sarvam", "avspeech"] = "sarvam"
    planner: Literal["anthropic", "ollama"] = "anthropic"
    selector: Literal["laya", "ollama"] = "laya"
    vlm: Literal["anthropic", "ollama"] = "anthropic"
    embeddings: Literal["ollama", "sentence_transformers"] = "ollama"
    jev_enabled: bool = False


class Models(_Section):
    anthropic_planner: str = "claude-sonnet-5-5"
    anthropic_vlm: str = "claude-sonnet-5-5"
    ollama_planner: str = ""
    ollama_vlm: str = ""
    ollama_embeddings: str = ""
    laya_checkpoint: str = ""
    sarvam_stt: str = ""
    sarvam_tts: str = ""
    whisperkit: str = ""


class Ollama(_Section):
    host: str = "http://localhost:11434"
    num_ctx: int = 8192
    keep_alive: str = "30m"


class Thresholds(_Section):
    """PRD §5.4 — conservative; loosen only when evals prove accuracy holds."""

    act_direct_p: float = 0.90
    act_direct_margin: float = 0.25
    act_verified_p: float = 0.75
    ambiguity_gap: float = 0.05
    skill_reuse_similarity: float = 0.85
    max_candidates: int = Field(default=15, le=15)


class Timeouts(_Section):
    preview_ms: int = Field(default=250, ge=1)
    step_ms: int = 4000
    settle_quiet_ms: int = 150
    settle_max_ms: int = 2000
    confirm_ms: int = 30000
    cloud_request_s: float = 15.0


class Budgets(_Section):
    max_steps: int = 60
    max_retries_per_tier: int = 2
    wall_time_s: float = 600
    cost_limit_usd: float = 1.0


class Flags(_Section):
    speculative_execution: bool = False
    wake_word: bool = False
    run_recorder: bool = False


class Logging(_Section):
    level: Literal["debug", "info", "warning", "error"] = "info"
    to_file: bool = True
    otel_exporter: Literal["none", "console"] = "none"


class Config(_Section):
    mode: Mode = "hybrid"
    providers: Providers = Providers()
    models: Models = Models()
    ollama: Ollama = Ollama()
    thresholds: Thresholds = Thresholds()
    timeouts: Timeouts = Timeouts()
    budgets: Budgets = Budgets()
    flags: Flags = Flags()
    logging: Logging = Logging()


def config_path() -> Path:
    return support_dir() / "config.toml"


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path | None = None, *, write_default: bool = True) -> Config:
    """Load config.toml over defaults. Unknown keys are an error (typos must not silently pass)."""
    path = path or config_path()
    if not path.exists():
        cfg = Config()
        if write_default:
            save_config(cfg, path)
        return cfg
    with path.open("rb") as f:
        data = tomllib.load(f)
    return Config.model_validate(_merge(Config().model_dump(), data))


def save_config(cfg: Config, path: Path | None = None) -> None:
    path = path or config_path()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        tomli_w.dump(cfg.model_dump(), f)
    tmp.replace(path)
