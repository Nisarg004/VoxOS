"""Provider API keys (ADR-0007: a `.env` file at the repo root, by the user's decision).

Lookup order for each key:
1. the process environment (`OPENROUTER_API_KEY`, ...), for CI and one-off runs;
2. the `.env` file: `$VOXOS_ENV_FILE`, else `<repo>/.env` (git-ignored; created with mode 0600);
3. the macOS Keychain (service `com.voxos.app`, account e.g. `openrouter_api_key`). In the app's brain the app
   reads its own items and hands them over in the launch environment (ADR-0033); `serve` takes them out of
   `os.environ` at once, so child processes (Chrome) don't inherit them. Any other process asks `security`.

The `.env` file is parsed here and never loaded into `os.environ`, so child processes do not inherit the
keys. Values are never logged and never put in exceptions.
"""

from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import MutableMapping
from pathlib import Path
from typing import Protocol

SERVICE = "com.voxos.app"
SECURITY = "/usr/bin/security"
OPENROUTER = "openrouter_api_key"
SARVAM = "sarvam_api_key"
ITEM_NOT_FOUND = 44  # `security` exit status for errSecItemNotFound

# Keychain account → environment / .env variable name.
ENV_NAMES = {OPENROUTER: "OPENROUTER_API_KEY", SARVAM: "SARVAM_API_KEY"}
REPO_ROOT = Path(__file__).resolve().parents[3]


class SecretStore(Protocol):
    def get(self, account: str) -> str | None: ...


class KeychainError(RuntimeError):
    pass


class KeychainSecrets:
    def __init__(self, service: str = SERVICE, timeout_s: float = 5.0, binary: str = SECURITY) -> None:
        self.service = service
        self.timeout_s = timeout_s
        self.binary = binary

    def get(self, account: str) -> str | None:
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, fixed binary
                [self.binary, "find-generic-password", "-s", self.service, "-a", account, "-w"],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise KeychainError(f"could not run {self.binary}: {type(e).__name__}") from None
        if proc.returncode == ITEM_NOT_FOUND:
            return None
        if proc.returncode != 0:
            # stderr names the item, never the secret.
            raise KeychainError(f"Keychain read of {account!r} failed (exit {proc.returncode})")
        value = proc.stdout.rstrip("\n")
        return value or None

    def has(self, account: str) -> bool:
        """Whether the item exists, without reading its value (no `-w`: the secret never enters this
        process)."""
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, fixed binary
                [self.binary, "find-generic-password", "-s", self.service, "-a", account],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise KeychainError(f"could not run {self.binary}: {type(e).__name__}") from None
        return proc.returncode == 0


class MemorySecrets:
    """For tests: secrets held in memory."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self._values = dict(values or {})

    def get(self, account: str) -> str | None:
        return self._values.get(account)


def env_file_path() -> Path:
    override = os.environ.get("VOXOS_ENV_FILE")
    return Path(override) if override else REPO_ROOT / ".env"


def parse_env_file(text: str) -> dict[str, str]:
    """`KEY=value` lines; `#` comments, blank lines and an `export ` prefix allowed; quotes stripped."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[key.strip()] = value
    return out


class EnvFileSecrets:
    """Reads keys from a `.env` file (re-read on every lookup, so edits apply at the next task)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or env_file_path()

    def get(self, account: str) -> str | None:
        name = ENV_NAMES.get(account, account.upper())
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise KeychainError(f"could not read {self.path}: {type(e).__name__}") from None
        return parse_env_file(text).get(name) or None

    def world_readable(self) -> bool:
        try:
            return bool(self.path.stat().st_mode & (stat.S_IRGRP | stat.S_IROTH))
        except FileNotFoundError:
            return False


class ProcessEnvSecrets:
    def get(self, account: str) -> str | None:
        return os.environ.get(ENV_NAMES.get(account, account.upper())) or None


# The app's hand-over (Swift `KeyHandover`): the marker says "the app looked in the Keychain", so the brain
# never runs `security` itself (macOS would ask the user to let that tool read the app's items).
HANDED_MARKER = "VOXOS_KEYS_FROM_APP"
HANDED_PREFIX = "VOXOS_KEYCHAIN_"
_handed: MemorySecrets | None = None


def adopt_handed_keys(environ: MutableMapping[str, str] | None = None) -> bool:
    """Take the app's Keychain keys out of the environment into memory. Called first in `serve`."""
    global _handed
    env = os.environ if environ is None else environ
    marked = env.pop(HANDED_MARKER, None) == "1"
    values = {a: v for a, name in ENV_NAMES.items() if (v := env.pop(HANDED_PREFIX + name, None))}
    _handed = MemorySecrets(values) if marked else None
    return marked


class ChainSecrets:
    """First store that has the key wins."""

    def __init__(self, *stores: SecretStore) -> None:
        self.stores = stores

    def get(self, account: str) -> str | None:
        for store in self.stores:
            try:
                value = store.get(account)
            except KeychainError:
                continue
            if value:
                return value
        return None


def default_secrets() -> SecretStore:
    keychain: SecretStore = _handed if _handed is not None else KeychainSecrets()
    return ChainSecrets(ProcessEnvSecrets(), EnvFileSecrets(), keychain)
