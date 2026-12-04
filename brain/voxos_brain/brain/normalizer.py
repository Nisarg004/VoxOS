"""Command normalizer (PRD §5.5), runs before the router. Deterministic, no models.

- Unicode NFC, whitespace collapsed.
- Secrets in the command ("password hunter2", "OTP 123456", "PIN 4321", "CVV 123") are masked before the
  text goes anywhere (router, planner, logs): VoxOS never types them (PRD §8), and they must not reach a cloud
  model. `secret_masked` tells the planner the user tried to dictate one.
- Number words → digits ("five" → 5, "paanch" → 5). Hindi "do" (two) is left alone: in Hinglish it is
  almost always the verb ("daal do").
- Relative dates resolved in the user's time zone: today/aaj, yesterday, tomorrow, this/last/next month,
  "is mahine", "pichle mahine", "agle mahine". Ambiguous "kal" (yesterday or tomorrow) is not resolved.
- A romanized copy of Devanagari text, as a hint for components that read Roman script better. The original
  text is always kept: the planner sees both, and literal values (names, queries) come from the original.
- Entity matching against memory (contacts, clients, apps) arrives with memory in Phase 8: `entities` is
  empty until then.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal
from zoneinfo import ZoneInfo

Language = Literal["hi-IN", "en-IN", "mixed"]

SECRET_MASK = "[secret withheld]"  # noqa: S105 (a placeholder, not a password)
_SECRET_RE = re.compile(
    r"(?P<kw>\b(?:password|passcode|passwd|pass\s*word|pin|otp|cvv|cvc)\b|पासवर्ड|ओटीपी|पिन)"
    r"(?P<sep>\s*(?:is|hai|=|:|-)?\s*)"
    r"(?P<val>['\"]?[^\s'\"]{3,}['\"]?)",
    re.IGNORECASE,
)
# Words that follow a secret keyword without being the secret itself ("type the password", "password box").
_NOT_A_SECRET = {
    "box",
    "field",
    "daal",
    "daalo",
    "dalo",
    "do",
    "type",
    "enter",
    "likho",
    "bharo",
    "the",
    "my",
    "your",
    "field.",
    "box.",
    "manually",
    "yourself",
    "khud",
    "karo",
    "and",
    "aur",
    "please",
    "screen",
    "wala",
    "wali",
    "for",
    "of",
    "in",
    "into",
    "se",
    "ko",
    "ka",
    "ki",
    "ke",
}

_EN_NUM = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}
_HI_NUM = {
    # Roman Hindi words that are also common names or English words ("Das", "bees", "char", "nau", "sau")
    # are left out: a wrong digit inside a name is worse than a missed number.
    "ek": 1,
    "teen": 3,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "chhah": 6,
    "saat": 7,
    "aath": 8,
    "gyarah": 11,
    "barah": 12,
    "pandrah": 15,
    "pachaas": 50,
    "pachas": 50,
    "एक": 1,
    "दो": 2,
    "तीन": 3,
    "चार": 4,
    "पांच": 5,
    "पाँच": 5,
    "छह": 6,
    "सात": 7,
    "आठ": 8,
    "नौ": 9,
    "दस": 10,
    "बीस": 20,
    "पचास": 50,
    "सौ": 100,
}
_NUM_WORDS = {**_EN_NUM, **_HI_NUM}
_NUM_RE = re.compile(
    r"(?<![\w'])(" + "|".join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True)) + r")(?![\w'])", re.I
)
_PRONOUN_ONE = {
    "this",
    "that",
    "the",
    "which",
    "each",
    "every",
    "any",
    "no",
    "some",
    "another",
    "other",
    "first",
    "last",
    "next",
    "new",
    "old",
    "right",
    "wrong",
    "same",
}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")
_HINGLISH = {
    "karo",
    "kar",
    "kholo",
    "daalo",
    "daal",
    "dalo",
    "bhejo",
    "bhej",
    "hatao",
    "mitao",
    "dikhao",
    "batao",
    "chalao",
    "band",
    "naam",
    "mahine",
    "aaj",
    "kal",
    "pichle",
    "agle",
    "wala",
    "wali",
    "ko",
    "ka",
    "ki",
    "hai",
    "nahi",
    "haan",
    "ruko",
    "chalo",
    "likho",
    "bharo",
    "khojo",
    "dhundho",
    "abhi",
    "jaldi",
}

# Rough Devanagari → Roman (ITRANS-like). A hint only; never used for literal values.
_VOWELS = {
    "अ": "a",
    "आ": "aa",
    "इ": "i",
    "ई": "ee",
    "उ": "u",
    "ऊ": "oo",
    "ए": "e",
    "ऐ": "ai",
    "ओ": "o",
    "औ": "au",
    "ऋ": "ri",
}
_SIGNS = {
    "ा": "aa",
    "ि": "i",
    "ी": "ee",
    "ु": "u",
    "ू": "oo",
    "े": "e",
    "ै": "ai",
    "ो": "o",
    "ौ": "au",
    "ृ": "ri",
    "ॉ": "o",
    "ॅ": "e",
}
_CONS = {
    "क": "k",
    "ख": "kh",
    "ग": "g",
    "घ": "gh",
    "ङ": "n",
    "च": "ch",
    "छ": "chh",
    "ज": "j",
    "झ": "jh",
    "ञ": "n",
    "ट": "t",
    "ठ": "th",
    "ड": "d",
    "ढ": "dh",
    "ण": "n",
    "त": "t",
    "थ": "th",
    "द": "d",
    "ध": "dh",
    "न": "n",
    "प": "p",
    "फ": "ph",
    "ब": "b",
    "भ": "bh",
    "म": "m",
    "य": "y",
    "र": "r",
    "ल": "l",
    "व": "v",
    "श": "sh",
    "ष": "sh",
    "स": "s",
    "ह": "h",
    "क़": "q",
    "ख़": "kh",
    "ग़": "gh",
    "ज़": "z",
    "ड़": "r",
    "ढ़": "rh",
    "फ़": "f",
}
_VIRAMA, _ANUSVARA, _CHANDRABINDU, _VISARGA, _NUKTA = "\u094d", "\u0902", "\u0901", "\u0903", "\u093c"

_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


@dataclass(frozen=True)
class DateHint:
    phrase: str  # as written
    resolved: str  # ISO date, or "YYYY-MM" for a month


@dataclass(frozen=True)
class Normalized:
    original: str  # NFC, secrets masked: the only form that leaves this module
    text: str  # + number words as digits
    language: Language
    romanized: str | None = None  # when the command has Devanagari
    dates: tuple[DateHint, ...] = ()
    secret_masked: bool = False
    entities: tuple[str, ...] = field(default=())  # Phase 8 (memory)
    spoken: bool = False  # came from speech-to-text (ADR-0010)

    def for_planner(self) -> str:
        lines = [f"Command: {self.original}"]
        if self.text != self.original:
            lines.append(f"Normalized: {self.text}")
        if self.romanized and self.spoken:
            lines.append(f"Romanized: {self.romanized}")
            lines.append(
                "This command was SPOKEN: speech-to-text writes Hindi words in Devanagari even when they are "
                "names or values. Type names and values in the script the screen uses (Latin on an English "
                "screen, e.g. 'आशा Traders' → 'Asha Traders', 'कुमार' → 'Kumar'), unless the user asked for "
                "Hindi text."
            )
        elif self.romanized:
            lines.append(f"Romanized (hint only, keep literal values from the command): {self.romanized}")
        for d in self.dates:
            lines.append(f'"{d.phrase}" means {d.resolved}')
        if self.secret_masked:
            lines.append(
                "The user dictated a secret (password/OTP/PIN). It was withheld: never type it; the user "
                "must enter it themselves (handoff)."
            )
        return "\n".join(lines)


def transliterate(text: str) -> str:
    out: list[str] = []
    chars = list(text)
    for i, ch in enumerate(chars):
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if ch in _CONS:
            out.append(_CONS[ch])
            # Inherent 'a' unless a vowel sign or virama follows, or at the end of a word.
            if nxt not in _SIGNS and nxt not in (_VIRAMA, _NUKTA) and nxt and _DEVANAGARI.match(nxt):
                out.append("a")
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in _SIGNS:
            out.append(_SIGNS[ch])
        elif ch in (_ANUSVARA, _CHANDRABINDU):
            out.append("n")
        elif ch == _VISARGA:
            out.append("h")
        elif ch in (_VIRAMA, _NUKTA):
            continue
        else:
            out.append(ch)
    return "".join(out)


def detect_language(text: str) -> Language:
    has_dev = bool(_DEVANAGARI.search(text))
    has_lat = bool(_LATIN.search(text))
    words = {w.lower() for w in re.findall(r"[A-Za-z]+", text)}
    hinglish = bool(words & _HINGLISH)
    if has_dev and not has_lat:
        return "hi-IN"
    if has_dev or hinglish:
        return "mixed"
    return "en-IN"


def mask_secrets(text: str) -> tuple[str, bool]:
    masked = False

    def repl(m: re.Match[str]) -> str:
        nonlocal masked
        val = m.group("val").strip("'\"")
        if val.lower() in _NOT_A_SECRET:
            return m.group(0)
        masked = True
        return f"{m.group('kw')}{m.group('sep')}{SECRET_MASK}"

    return _SECRET_RE.sub(repl, text), masked


def numbers_to_digits(text: str) -> str:
    text = text.translate(_DIGITS)

    def repl(m: re.Match[str]) -> str:
        word = m.group(1)
        before = text[: m.start()].split()
        if word.lower() == "one" and before and before[-1].lower() in _PRONOUN_ONE:
            return word  # "this one", "the other one": a pronoun, not a number
        return str(_NUM_WORDS[word.lower()])

    return _NUM_RE.sub(repl, text)


def _month(d: dt.date, delta: int) -> str:
    m = d.month - 1 + delta
    return f"{d.year + m // 12:04d}-{m % 12 + 1:02d}"


_DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(today|aaj)\b|आज", re.I), "today"),
    (re.compile(r"\byesterday\b|\bbeeta\s+kal\b", re.I), "yesterday"),
    (re.compile(r"\btomorrow\b|\baane\s+wala\s+kal\b", re.I), "tomorrow"),
    (re.compile(r"\b(this\s+month|is\s+mahine)\b|इस\s+महीने", re.I), "this_month"),
    (re.compile(r"\b(last\s+month|pichle\s+mahine|previous\s+month)\b|पिछले\s+महीने", re.I), "last_month"),
    (re.compile(r"\b(next\s+month|agle\s+mahine)\b|अगले\s+महीने", re.I), "next_month"),
]


def resolve_dates(text: str, today: dt.date) -> tuple[DateHint, ...]:
    out: list[DateHint] = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(text):
            resolved = {
                "today": today.isoformat(),
                "yesterday": (today - dt.timedelta(days=1)).isoformat(),
                "tomorrow": (today + dt.timedelta(days=1)).isoformat(),
                "this_month": _month(today, 0),
                "last_month": _month(today, -1),
                "next_month": _month(today, 1),
            }[kind]
            if kind.endswith("month"):
                y, mo = resolved.split("-")
                resolved = f"{resolved} ({_MONTHS[int(mo) - 1]} {y})"
            out.append(DateHint(m.group(0), resolved))
    return tuple(out)


def normalize(text: str, *, now: dt.datetime | None = None, tz: str = "Asia/Kolkata") -> Normalized:
    zone = ZoneInfo(tz)
    now = (now or dt.datetime.now(zone)).astimezone(zone)
    clean = " ".join(unicodedata.normalize("NFC", text).split())
    clean, masked = mask_secrets(clean)
    digits = numbers_to_digits(clean)
    lang = detect_language(clean)
    roman = transliterate(clean) if _DEVANAGARI.search(clean) else None
    return Normalized(
        original=clean,
        text=digits,
        language=lang,
        romanized=roman,
        dates=resolve_dates(clean, now.date()),
        secret_masked=masked,
    )
