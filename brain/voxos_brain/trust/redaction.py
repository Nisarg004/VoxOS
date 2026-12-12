"""PII redaction applied before anything is logged or sent to a cloud model (PRD §8, ADR-0018).

The same rules run in the app (`VoxCore/Redactor.swift`); both are held to the shared fixtures in
`shared/fixtures/redaction/cases.json`. Patterns are written identically in both languages: explicit
lookaround boundaries (not `\\b`), ASCII and Devanagari digits. Order matters: more specific patterns run
first (an email before a UPI id, GSTIN before the PAN it contains, card before account).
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
    # Returns the replacement; returning the match unchanged keeps it (e.g. a failed card checksum).
    replace: Callable[[re.Match[str]], str]


D = "[0-9\u0966-\u096f]"  # a digit, ASCII or Devanagari
NOT_D_BEFORE = "(?<![0-9\u0966-\u096f])"
NOT_D_AFTER = "(?![0-9\u0966-\u096f])"
NOT_ALNUM_BEFORE = "(?<![A-Za-z0-9])"
NOT_ALNUM_AFTER = "(?![A-Za-z0-9])"
_DEVANAGARI_ZERO = 0x0966

# Words that mark the next number as a bank account even when it is short or timestamp-shaped.
ACCOUNT_KEYWORDS = ("a/c", "acct", "account", "acc no", "khata", "खाता", "bank")
ACCOUNT_CONTEXT = 24  # characters before the number searched for a keyword


def _fixed(label: str) -> Callable[[re.Match[str]], str]:
    return lambda _m: f"[{label}]"


def _ascii_digits(text: str) -> str:
    return "".join(
        chr(ord("0") + ord(c) - _DEVANAGARI_ZERO) if "\u0966" <= c <= "\u096f" else c
        for c in text
        if c.isdigit()
    )


def _gstin_partial(m: re.Match[str]) -> str:
    # Keep the state code and last 3 characters so a human can still tell clients apart.
    g = m.group(0)
    return f"{g[:2]}{'*' * 10}{g[-3:]}"


def luhn_ok(digits: str) -> bool:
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
    digits = _ascii_digits(m.group(0))
    return "[CARD]" if 13 <= len(digits) <= 19 and luhn_ok(digits) else m.group(0)


def _epoch_shaped(digits: str) -> bool:
    """Unix time in seconds (10 digits) or milliseconds (13 digits), years 2017-2033: log timestamps."""
    return len(digits) in (10, 13) and digits[0] == "1" and digits[1] in "56789"


def _account(m: re.Match[str]) -> str:
    digits = _ascii_digits(m.group(0))
    before = m.string[max(0, m.start() - ACCOUNT_CONTEXT) : m.start()].lower()
    if any(k in before for k in ACCOUNT_KEYWORDS):
        return "[ACCOUNT]"
    if len(digits) >= 11 and not _epoch_shaped(digits):
        return "[ACCOUNT]"
    return m.group(0)


RULES: tuple[Rule, ...] = (
    Rule("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), _fixed("EMAIL")),
    Rule(
        "upi",
        re.compile(r"(?<![A-Za-z0-9._-])[A-Za-z0-9._-]{2,}@[A-Za-z]{2,}(?![A-Za-z0-9.@])"),
        _fixed("UPI"),
    ),
    Rule(
        "gstin",
        re.compile(NOT_ALNUM_BEFORE + r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]" + NOT_ALNUM_AFTER),
        _gstin_partial,
    ),
    Rule("pan", re.compile(NOT_ALNUM_BEFORE + r"[A-Z]{5}[0-9]{4}[A-Z]" + NOT_ALNUM_AFTER), _fixed("PAN")),
    # Card IIN ranges start with 2-6 or 8 (RuPay); this also spares epoch timestamps (1…).
    Rule(
        "card",
        re.compile(NOT_D_BEFORE + "[2-68\u0968-\u096c\u096e](?:[ -]?" + D + "){12,18}" + NOT_D_AFTER),
        _card,
    ),
    # Phone before Aadhaar so "+919876543210" is not read as a 12-digit Aadhaar.
    Rule(
        "phone",
        re.compile(
            "(?:\\+91[ -]?|" + NOT_D_BEFORE + "[0\u0966]|(?<![0-9\u0966-\u096f+]))"
            "[6-9\u096c-\u096f]" + D + "{4}[ -]?" + D + "{5}" + NOT_D_AFTER
        ),
        _fixed("PHONE"),
    ),
    Rule(
        "aadhaar",
        re.compile(
            "(?<![0-9\u0966-\u096f+])[2-9\u0968-\u096f]"
            + D
            + "{3}[ -]?"
            + D
            + "{4}[ -]?"
            + D
            + "{4}"
            + NOT_D_AFTER
        ),
        _fixed("AADHAAR"),
    ),
    Rule(
        "account",
        re.compile("(?<![0-9\u0966-\u096fA-Za-z])" + D + "{9,18}(?![0-9\u0966-\u096fA-Za-z])"),
        _account,
    ),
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
