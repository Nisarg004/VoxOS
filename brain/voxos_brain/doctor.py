"""`python -m voxos_brain doctor` and `report` (ADR-0031, MIGRATE §4 P0).

doctor: what is missing and how to fix it, in plain words. The app's own permissions come from
`<support>/readiness.json`, which VoxOS.app writes when it checks them (a terminal has its own grants, so
the brain can't ask macOS for the app's). API keys are reported by name and where they were found, never by
value.

report: doctor's checks plus versions and the last log lines, for a bug report. Logs are redacted when
written; the report redacts them again and replaces every configured key value and every 64-hex token with a
marker. It holds no request text beyond what the (redacted) logs hold, and no screen content.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import platform
import re
import stat
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voxos_brain import __version__
from voxos_brain.config import load_config, logs_dir
from voxos_brain.providers.secrets import (
    ENV_NAMES,
    EnvFileSecrets,
    KeychainSecrets,
    ProcessEnvSecrets,
    default_secrets,
)
from voxos_brain.trust.redaction import redact

log = logging.getLogger("voxos.doctor")

READINESS_MAX_AGE_H = 24 * 7
NEEDED = ("accessibility", "screen_recording", "microphone")
TOKEN = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])")
# Key shapes even when they are not the key configured now (an old or rotated one in a log).
KEY_SHAPES = re.compile(r"(?<![A-Za-z0-9])(?:sk|rk|pk)-[A-Za-z0-9_-]{16,}|\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")
HOME = re.compile(re.escape(str(Path.home())))


@dataclass
class Check:
    name: str
    ok: bool | None  # None = a warning: works, but worth fixing
    detail: str
    fix: str | None = None


def _private(path: Path) -> bool:
    return stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def check_support(home: Path) -> Check:
    if not home.exists():
        return Check("support folder", False, f"{home} is missing", "Open VoxOS.app once.")
    if not _private(home):
        return Check("support folder", False, f"{home} can be read by other users", f"chmod 700 '{home}'")
    return Check("support folder", True, str(home))


def check_config() -> Check:
    try:
        cfg = load_config()
    except Exception as e:
        return Check(
            "config", False, f"config.toml is invalid: {e}", "Fix or delete config.toml; defaults apply."
        )
    return Check("config", True, f"mode {cfg.mode}, planner {cfg.models.planner or '(not set)'}")


def default_stores() -> list[tuple[str, Any]]:
    return [("environment", ProcessEnvSecrets()), (".env", EnvFileSecrets()), ("Keychain", KeychainSecrets())]


def _present(store: Any, account: str) -> bool:
    """Whether a store holds the key. The Keychain is asked without reading the value."""
    has = getattr(store, "has", None)
    return bool(has(account)) if callable(has) else bool(store.get(account))


def check_keys(
    stores: list[tuple[str, Any]] | None = None, env_file: EnvFileSecrets | None = None
) -> list[Check]:
    stores = default_stores() if stores is None else stores
    out = []
    for account, env_name in ENV_NAMES.items():
        where = []
        for label, store in stores:
            try:
                if _present(store, account):
                    where.append(label)
            except Exception as e:  # a store that can't be read (e.g. Keychain locked) is reported, not fatal
                log.info("key store unreadable", extra={"store": label, "error": type(e).__name__})
        if where:
            out.append(Check(f"key {env_name}", True, "found in " + ", ".join(where)))
        else:
            out.append(
                Check(
                    f"key {env_name}",
                    False,
                    "not found",
                    f"Add {env_name} to .env (mode 600) or the Keychain.",
                )
            )
    env_file = env_file or EnvFileSecrets()
    if env_file.path.exists() and env_file.world_readable():
        out.append(
            Check(
                ".env file", False, f"{env_file.path} can be read by others", f"chmod 600 '{env_file.path}'"
            )
        )
    return out


def check_readiness(home: Path, now: datetime | None = None) -> list[Check]:
    path = home / "readiness.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return [Check("app permissions", None, "VoxOS.app hasn't reported yet", "Open VoxOS.app once.")]
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        return [Check("app permissions", None, "readiness.json is unreadable", "Open VoxOS.app once.")]
    now = now or datetime.now(UTC)
    out = []
    try:
        written = datetime.fromisoformat(str(data.get("written_at")).replace("Z", "+00:00"))
        if written.tzinfo is None:
            written = written.replace(tzinfo=UTC)
        age_h: float | None = (now - written).total_seconds() / 3600
    except ValueError:
        age_h = None
    raw_perms = data.get("permissions")
    perms: dict[str, Any] = raw_perms if isinstance(raw_perms, dict) else {}
    for name in NEEDED:
        status = perms.get(name, "unknown")
        label = name.replace("_", " ").title()
        if status == "granted":
            out.append(Check(f"app: {label}", True, "granted"))
        else:
            out.append(
                Check(
                    f"app: {label}",
                    False,
                    status.replace("_", " "),
                    f"System Settings > Privacy & Security > {label}: turn on VoxOS, then reopen VoxOS.",
                )
            )
    if age_h is not None and age_h > READINESS_MAX_AGE_H:
        out.append(
            Check("app permissions", None, f"last checked {age_h / 24:.0f} days ago", "Open VoxOS.app.")
        )
    if mode := data.get("acting_mode"):
        out.append(Check("acting mode", True, str(mode)))
    return out


def check_running(home: Path) -> Check:
    ipc = home / "ipc.json"
    if not ipc.exists():
        return Check("brain", None, "not running", "Open VoxOS.app (it starts the brain).")
    try:
        pid = int(json.loads(ipc.read_text()).get("pid", 0))
        if pid <= 0:
            raise ValueError("no pid")
        os.kill(pid, 0)
    except (ValueError, ProcessLookupError, PermissionError, json.JSONDecodeError, AttributeError, TypeError):
        return Check("brain", None, "ipc.json is stale (no brain process)", "Open VoxOS.app.")
    sock = home / "control.sock"
    return Check(
        "brain", True, f"running (pid {pid}); control channel {'ready' if sock.exists() else 'missing'}"
    )


def check_extras() -> list[Check]:
    out = []
    for module, what, fix in (
        ("laya", "local decision model (optional)", "make bootstrap (installs PyTorch)"),
        ("mcp", "MCP server for other agents (optional)", "cd brain && uv sync --extra mcp"),
    ):
        found = importlib.util.find_spec(module) is not None
        out.append(
            Check(
                what,
                True if found else None,
                "installed" if found else "not installed",
                None if found else fix,
            )
        )
    return out


def check_audit(home: Path) -> Check:
    path = home / "audit.db"
    if not path.exists():
        return Check("audit log", None, "no audit log yet")
    from voxos_brain.trust.audit import AuditLog

    audit = AuditLog(path)
    try:
        v = audit.verify()
    finally:
        audit.close()
    if v.ok:
        return Check("audit log", True, "hash chain intact")
    return Check("audit log", False, "hash chain broken", "python -m voxos_brain audit verify")


def support_path() -> Path:
    """The support folder's path, without creating or fixing it (support_dir() does both)."""
    env = os.environ.get("VOXOS_HOME")
    return Path(env) if env else Path.home() / "Library" / "Application Support" / "VoxOS"


def run_checks(home: Path | None = None) -> list[Check]:
    home = home or support_path()
    return [
        check_support(home),
        check_config(),
        *check_keys(),
        *check_readiness(home),
        check_running(home),
        *check_extras(),
        check_audit(home),
    ]


def render(checks: Iterable[Check]) -> str:
    lines = []
    for c in checks:
        mark = "✓" if c.ok else ("!" if c.ok is None else "✗")
        lines.append(f"{mark} {c.name}: {c.detail}" + (f"\n    → {c.fix}" if c.fix and not c.ok else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------------- report
def _secret_values() -> list[str]:
    store = default_secrets()
    values = []
    for account in ENV_NAMES:
        try:
            v = store.get(account)
        except Exception:
            v = None
        if v and len(v) >= 8:
            values.append(v)
    return values


def scrub(text: str, secrets: Iterable[str]) -> str:
    for s in secrets:
        text = text.replace(s, "[key]")
    text = KEY_SHAPES.sub("[key]", text)
    text = TOKEN.sub("[token]", text)
    text = HOME.sub("~", text)
    return str(redact(text))


def tail(path: Path, lines: int) -> list[str]:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
            data = f.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return []
    return data.splitlines()[-lines:]


def report(home: Path | None = None, *, log_lines: int = 200) -> str:
    home = home or support_path()
    secrets = _secret_values()
    checks = run_checks(home)
    head = {
        "voxos_brain": __version__,
        "python": sys.version.split()[0],
        "macos": platform.mac_ver()[0],
        "machine": platform.machine(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    parts = ["# VoxOS report", json.dumps(head, indent=1), "## Checks", render(checks)]
    for log_file in sorted(logs_dir().glob("*.jsonl")):
        parts.append(f"## {log_file.name} (last {log_lines} lines)")
        parts.append("\n".join(scrub(line, secrets) for line in tail(log_file, log_lines)))
    return scrub("\n\n".join(parts), secrets) + "\n"


def doctor_main(as_json: bool = False) -> int:
    checks = run_checks()
    print(
        json.dumps([asdict(c) for c in checks], ensure_ascii=False, indent=1) if as_json else render(checks)
    )
    return 1 if any(c.ok is False for c in checks) else 0
