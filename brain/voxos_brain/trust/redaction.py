"""PII redaction applied before anything is logged or sent to a cloud model (PRD §8).

Phase 0 provides the hook and a baseline pattern set; Phase 7 hardens it with the full fixture suite.
Order matters: more specific patterns (GSTIN contains a PAN) run first.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    replace: Callable[[re.Match[str]], str]


def _fixed(label: str) -> Callable[[re.Match[str]], str]:
    return lambda _m: f"[{label}]"


def _gstin_partial(m: re.Match[str]) -> str:
    # Keep the state code and last 3 characters so a human can still tell clients apart.
    g = m.group(0)
    return f"{g[:2]}{'*' * 10}{g[-3:]}"


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card(m: re.Match[str]) -> str:
    digits = re.sub(r"[ -]", "", m.group(0))
    return "[CARD]" if _luhn_ok(digits) else m.group(0)


RULES: tuple[Rule, ...] = (
    Rule("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), _fixed("EMAIL")),
    Rule("gstin", re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b"), _gstin_partial),
    Rule("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), _fixed("PAN")),
    Rule("card", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), _card),
    Rule("aadhaar", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b"), _fixed("AADHAAR")),
    Rule("phone", re.compile(r"(?<![\w])(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}\b"), _fixed("PHONE")),
    Rule("account", re.compile(r"\b\d{9,18}\b"), _fixed("ACCOUNT")),
)

# Keys whose values are secrets: dropped entirely, never pattern-matched.
SECRET_KEYS = frozenset(
    {
        "token",
        "secrets",
        "api_key",
        "password",
        "authorization",
        "anthropic_api_key",
        "sarvam_api_key",
        "jev_api_key",
    }
)


def redact_text(text: str) -> str:
    for rule in RULES:
        text = rule.pattern.sub(rule.replace, text)
    return text


def redact(value: Any) -> Any:
    """Recursively redact strings inside JSON-like data. Secret keys are replaced wholesale."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {k: ("[SECRET]" if str(k).lower() in SECRET_KEYS else redact(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


# Kinds VoxOS never types, even when the user dictates them (PRD §8: card numbers, bank credentials).
NEVER_RESTORE = frozenset({"CARD", "ACCOUNT"})
_TOKEN = re.compile(r"\[\[([A-Z]+)_(\d+)\]\]")


class Vault:
    """Reversible redaction for one cloud call (ADR-0008).

    PII in a prompt is replaced by stable placeholders (`[[EMAIL_1]]`), so the cloud model never sees it
    (PRD §8) but can still refer to it: the reply's placeholders are restored to the real values on the Mac,
    just before acting. The same value always gets the same placeholder. Card and bank-account numbers are
    never restored (`restore` leaves those placeholders in place; callers refuse to act on them).
    """

    def __init__(self) -> None:
        self._by_value: dict[tuple[str, str], str] = {}
        self._by_token: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._by_value:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            token = f"[[{kind}_{self._counts[kind]}]]"
            self._by_value[key] = token
            self._by_token[token] = value
        return self._by_value[key]

    def redact(self, text: str) -> str:
        for rule in RULES:
            kind = rule.name.upper()

            def sub(m: re.Match[str], rule: Rule = rule, kind: str = kind) -> str:
                if rule.replace(m) == m.group(0):  # e.g. a digit run that fails the card checksum
                    return m.group(0)
                return self._token(kind, m.group(0))

            text = rule.pattern.sub(sub, text)
        return text

    def restore(self, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            if m.group(1) in NEVER_RESTORE:
                return m.group(0)
            return self._by_token.get(m.group(0), m.group(0))

        return _TOKEN.sub(sub, text)

    @staticmethod
    def blocked(text: str) -> bool:
        """True when `text` still carries a placeholder VoxOS must never type (card, account)."""
        return any(m.group(1) in NEVER_RESTORE for m in _TOKEN.finditer(text))

    def restore_all(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.restore(value)
        if isinstance(value, Mapping):
            return {k: self.restore_all(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.restore_all(v) for v in value]
        return value
