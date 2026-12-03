"""Typed provider failures. Callers (L1/L2 loops, degradation) branch on `kind`, never on message text."""

from __future__ import annotations

from enum import StrEnum


class ErrorKind(StrEnum):
    missing_key = "missing_key"  # no secret in the Keychain for this provider
    auth = "auth"  # key rejected (401/403 auth)
    quota = "quota"  # out of credits or over a budget (402, 403 budget)
    rate_limit = "rate_limit"  # 429
    timeout = "timeout"
    unavailable = "unavailable"  # network down, 5xx, provider overloaded
    bad_request = "bad_request"  # 400/404/413/422: our request is wrong; retrying will not help
    invalid_output = "invalid_output"  # output failed schema validation after the repair attempt
    unsupported = "unsupported"  # e.g. more options than the selector accepts
    not_installed = "not_installed"  # optional local dependency missing (laya extra)


# Kinds where the same request may succeed later. Degradation counts these (PRD §3.1).
RETRYABLE = frozenset({ErrorKind.rate_limit, ErrorKind.timeout, ErrorKind.unavailable})


class ProviderError(Exception):
    def __init__(
        self,
        provider: str,
        kind: ErrorKind,
        message: str,
        *,
        status: int | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(f"{provider}: {kind}: {message}")
        self.provider = provider
        self.kind = kind
        self.message = message
        self.status = status
        self.retry_after_s = retry_after_s

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE
