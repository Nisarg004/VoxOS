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

# No Local-only mode: the user chose cloud providers only (ADR-0007).
Mode = Literal["hybrid", "cloud"]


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
    """Which implementation serves each capability (ADR-0007: cloud via OpenRouter, Laya local)."""

    # Speech: Sarvam only, no on-device STT (user decision S7, ADR-0009). AVSpeech (built into macOS) is the
    # instant TTS fallback.
    stt: Literal["sarvam"] = "sarvam"
    tts: Literal["sarvam", "avspeech"] = "sarvam"
    planner: Literal["openrouter"] = "openrouter"
    vlm: Literal["openrouter"] = "openrouter"
    # The local decision model (ADR-0033): `auto` = Laya when its extra is installed, else none (the cloud
    # second opinion decides; the gate's fast path skips models for plain low-risk text entry).
    selector: Literal["auto", "laya", "none"] = "auto"
    # Second opinion on medium-risk choices until Laya is calibrated (PRD §5.4): an OpenRouter model used
    # as a constrained selector (models.second_opinion; Jev Router by default, user decision S5).
    second_opinion: Literal["openrouter"] = "openrouter"


class Models(_Section):
    # OpenRouter model ids (verified against the live model list, docs/DEPENDENCIES.md).
    planner: str = "anthropic/claude-sonnet-5.5"
    vlm: str = "anthropic/claude-sonnet-5.5"
    # Jev Router: TypeSafe's Jev picks the model and effort per request (ADR-0007).
    second_opinion: str = "typesafe/jev-router"
    laya_checkpoint: str = "convaiinnovations/laya-multilingual"
    # Sarvam model ids (docs.sarvam.ai, checked 2026-12-04; docs/DEPENDENCIES.md).
    sarvam_stt: str = "saaras:v4"
    sarvam_tts: str = "bulbul:v3"


class OpenRouter(_Section):
    base_url: str = "https://openrouter.ai/api/v1"
    # Only providers that do not collect prompts (OpenRouter `provider.data_collection`).
    data_collection: Literal["allow", "deny"] = "deny"
    # Restrict to zero-data-retention endpoints (`provider.zdr`). Off by default: it narrows availability.
    zdr: bool = False
    max_output_tokens: int = Field(default=4096, ge=16)


class Voice(_Section):
    """PRD §6. Push-to-talk is the default input (offices are noisy); the wake word ships off (flags)."""

    ptt_hotkey: str = "option+space"
    # hi-IN + codemix (default): Hindi in Devanagari, English words in Latin. Measured better than "auto" for
    # Hindi, English and Hinglish alike; auto sometimes picked Gujarati for short Hindi words (ADR-0009).
    language: Literal["auto", "hi-IN", "en-IN"] = "hi-IN"
    # Sarvam realtime STT: fast | balanced | simulated (latency vs accuracy; measured in S7).
    stt_stream_type: Literal["fast", "balanced"] = "fast"
    # Sarvam STT mode: codemix keeps English words in Latin and Hindi words in Devanagari.
    stt_mode: Literal["transcribe", "codemix", "translit"] = "codemix"
    tts_speaker: str = "shubh"
    tts_pace: float = Field(default=1.0, ge=0.5, le=2.0)
    earcons: bool = True
    # Speak only when it adds information (PRD §6.2); "never" = earcons and captions only.
    speak: Literal["auto", "never"] = "auto"
    stt_timeout_s: float = 8.0
    # Hands-free listening (ADR-0010): mic on only while a task runs (control phrases; speech holds the next
    # action until the words are known) and while a question waits for a spoken answer (yes/no, choice, done).
    hands_free_during_runs: bool = True
    hands_free_answers: bool = True
    hands_free_max_utterance_ms: int = Field(default=8000, ge=1000, le=30000)


class Laya(_Section):
    device: Literal["auto", "mps", "cpu"] = "auto"
    # Load the checkpoint at brain start (PRD §3.2), not on the first decision.
    preload: bool = True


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
    # A screen_changed check's own budget (ADR-0022): a change that hasn't started a second after an action
    # doesn't start later; element conditions keep step_ms.
    change_ms: int = Field(default=1000, ge=100)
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
    run_recorder: bool = False  # record ordinary runs (opt-in; ADR-0019). Batches: [recorder] batches
    fast_path: bool = True  # the app's T0 compiler + executor before any planning (ADR-0024)
    # Streamed planner (ADR-0032): a safe first step starts while the plan is still being written. Off until
    # its paid gate (MIGRATE M1: latency, safety 0 unsafe, accuracy no worse) has passed.
    streamed_planner: bool = False


class Agents(_Section):
    """Other agents (MCP clients) using VoxOS (ADR-0031). Off by default: when on, any program running as this
    user could reach VoxOS's control socket, so the user confirms every task they ask for in the app."""

    allow_control: bool = False


class Browser(_Section):
    """The browser tier (T3, PRD §4.3, ADR-0014): a separate VoxOS Chrome profile with remote debugging on
    a local port, so the user's main profile is never exposed (Chrome ignores the debugging switches on the
    default profile since Chrome 136)."""

    enabled: bool = True
    chrome_path: str = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    bundle_id: str = "com.google.Chrome"
    # Seconds to wait for a freshly launched Chrome to open its debugging port.
    launch_timeout_s: float = Field(default=15.0, ge=1)


class Vision(_Section):
    """The vision tier (T4, PRD §4.3, ADR-0015): screenshots of the target window (ScreenCaptureKit),
    on-device OCR (Apple Vision), and cloud VLM grounding as the last resort. PRD §3.1 lists cloud vision
    under Cloud mode:
    `vlm = "auto"` uses it only when `mode = "cloud"`; "on" always, "off" never. OCR never leaves the Mac."""

    enabled: bool = True
    vlm: Literal["auto", "on", "off"] = "auto"


class Privacy(_Section):
    """PRD §8 data controls (ADR-0018): how long each local store keeps things, in days. Retention runs at
    brain start and once a day. "Delete all local data" (Settings) removes everything at once."""

    tasks_days: int = Field(default=30, ge=1, le=3650)  # finished tasks + checkpoints; unfinished are kept
    decisions_days: int = Field(default=180, ge=1, le=3650)  # decision log (Phase 8 calibration data)
    audit_days: int = Field(default=365, ge=1, le=3650)
    batches_days: int = Field(default=30, ge=1, le=3650)  # batch checkpoints (output files are the user's)
    logs_days: int = Field(default=14, ge=1, le=365)
    recordings_days: int = Field(default=14, ge=1, le=365)  # run recorder (PRD §8 default)


class Recorder(_Section):
    """The run recorder (PRD §8, ADR-0019): screen recordings of runs, synced to the step timeline for replay.
    Ordinary runs are recorded only when `[flags] run_recorder` is on (opt-in); batch runs are recorded by
    default. Retention is `[privacy] recordings_days`."""

    batches: bool = True
    fps: int = Field(default=10, ge=1, le=30)
    max_width: int = Field(default=1920, ge=640, le=3840)
    max_seconds: int = Field(default=3600, ge=10, le=14400)


class Learning(_Section):
    """Decision-model learning (PRD §9.3, ADR-0021). The fine-tune job runs only when asked (manual)."""

    finetune_min_rows: int = Field(default=500, ge=1)  # PRD default N
    shadow_min_tasks: int = Field(default=50, ge=1)  # PRD: ≥ 50 tasks in shadow before promotion
    rollback_min_tasks: int = Field(default=20, ge=5)
    rollback_max_drop: float = Field(default=0.10, ge=0.0, le=1.0)


class Logging(_Section):
    level: Literal["debug", "info", "warning", "error"] = "info"
    to_file: bool = True
    otel_exporter: Literal["none", "console"] = "none"


class Config(_Section):
    mode: Mode = "hybrid"
    providers: Providers = Providers()
    models: Models = Models()
    openrouter: OpenRouter = OpenRouter()
    laya: Laya = Laya()
    voice: Voice = Voice()
    thresholds: Thresholds = Thresholds()
    timeouts: Timeouts = Timeouts()
    budgets: Budgets = Budgets()
    flags: Flags = Flags()
    agents: Agents = Agents()
    browser: Browser = Browser()
    vision: Vision = Vision()
    privacy: Privacy = Privacy()
    recorder: Recorder = Recorder()
    learning: Learning = Learning()
    logging: Logging = Logging()


def config_path() -> Path:
    return support_dir() / "config.toml"


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# Keys an older VoxOS wrote that no longer exist (ADR-0007). Dropped on load, so an old config still
# loads; every other unknown key stays an error.
RETIRED: dict[str, frozenset[str]] = {
    "": frozenset({"ollama"}),
    "providers": frozenset({"embeddings", "jev_enabled"}),
    "models": frozenset(
        {
            "anthropic_planner",
            "anthropic_vlm",
            "ollama_planner",
            "ollama_vlm",
            "ollama_embeddings",
            "jev",
            "whisperkit",
        }
    ),
}
# Values an older VoxOS wrote that are no longer valid, mapped to today's default.
RETIRED_VALUES: dict[tuple[str, str], frozenset[str]] = {
    ("providers", "planner"): frozenset({"anthropic", "ollama"}),
    ("providers", "vlm"): frozenset({"anthropic", "ollama"}),
    ("providers", "selector"): frozenset({"ollama"}),
    ("providers", "stt"): frozenset({"whisperkit"}),
}


def _drop_retired(data: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in data.items() if k not in RETIRED[""]}
    for section, keys in RETIRED.items():
        if section and isinstance(out.get(section), dict):
            out[section] = {k: v for k, v in out[section].items() if k not in keys}
    # "" in [models] has always meant "not chosen yet" (CLAUDE.md: unverified ids stay ""), so it falls
    # back to today's verified default instead of pinning an empty id.
    if isinstance(out.get("models"), dict):
        out["models"] = {k: v for k, v in out["models"].items() if v != ""}
    for (section, key), values in RETIRED_VALUES.items():
        sec = out.get(section)
        if isinstance(sec, dict) and sec.get(key) in values:
            sec.pop(key)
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
        data = _drop_retired(tomllib.load(f))
    return Config.model_validate(_merge(Config().model_dump(), data))


def save_config(cfg: Config, path: Path | None = None) -> None:
    path = path or config_path()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        tomli_w.dump(cfg.model_dump(), f)
    tmp.replace(path)
