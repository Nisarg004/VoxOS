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
