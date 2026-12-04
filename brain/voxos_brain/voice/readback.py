"""Read-back (PRD §6.4): before a high-risk step, speak the key values so a mishearing or a wrong field shows.

- Amounts digit by digit ("12,500" → "1 2 5 0 0"), with the currency word.
- GSTIN (15 chars) in groups 2-10-3 (state code, PAN, entity/check); PAN (10) 5-4-1; phone numbers
  (10 digits) 5-5, with a +91 / 0 prefix spoken separately; account-like digit runs in groups of 4; OTP-like
  codes digit by digit.
- Names and other text as they are (the recipient's full name).

`spoken()` returns the text for TTS; the visible value stays as typed. Letters are spaced so TTS spells them.
Vault placeholders for cards/accounts are never restored (ADR-0008): those are read as "the saved card".
"""

from __future__ import annotations

import re

_GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]$")
_PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
_AMOUNT = re.compile(
    r"^(?P<cur>₹|rs\.?|inr)?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<cur2>₹|rs\.?|inr|rupees?)?$", re.I
)
_PHONE = re.compile(r"^(?P<pre>\+91|0)?[\s-]*(?P<num>[6-9]\d{4}[\s-]?\d{5})$")
_DIGITS = re.compile(r"^[\d\s-]{6,}$")
_PLACEHOLDER = re.compile(r"\[\[(CARD|ACCOUNT)_\d+\]\]")


def _spell(s: str) -> str:
    return " ".join(s)


def _groups(s: str, sizes: list[int]) -> str:
    out, i = [], 0
    for n in sizes:
        out.append(_spell(s[i : i + n]))
        i += n
    if i < len(s):
        out.append(_spell(s[i:]))
    return ", ".join(p for p in out if p)


def spoken(label: str, value: str, *, hindi: bool = False) -> str:
    v = value.strip()
    if not v:
        return v
    if _PLACEHOLDER.search(v):
        return "saved card" if "CARD" in v else "saved account"
    compact = v.replace(" ", "").upper()
    if _GSTIN.match(compact):
        return _groups(compact, [2, 10, 3])
    if _PAN.match(compact):
        return _groups(compact, [5, 4, 1])
    ph = _PHONE.match(v)
    if ph:
        num = re.sub(r"\D", "", ph.group("num"))
        pre = (ph.group("pre") or "").replace("+", "plus ")
        body = _groups(num, [5, 5])
        return f"{_spell(pre) if pre == '0' else pre}, {body}" if pre else body
    am = _AMOUNT.match(v)
    is_money = bool(am and (am.group("cur") or am.group("cur2") or _money_label(label)))
    if am and is_money:
        num = am.group("num").replace(",", "")
        whole, _, frac = num.partition(".")
        out = _spell(whole)
        if frac.strip("0"):
            out += (" point " if not hindi else " dashamlav ") + _spell(frac)
        return f"{out} {'rupaye' if hindi else 'rupees'}"
    if _DIGITS.match(v):
        d = re.sub(r"\D", "", v)
        return _spell(d) if len(d) <= 8 else _groups(d, [4] * (len(d) // 4))
    return v


def _money_label(label: str) -> bool:
    lab = label.lower()
    return any(
        w in lab for w in ("amount", "price", "total", "fee", "tax", "rakam", "paisa", "rs", "₹", "salary")
    )
