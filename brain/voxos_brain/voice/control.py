"""Control phrases (PRD §6.3), matched locally on partial and final transcripts.

"ruko", "stop", "bas", "cancel" → stop. "pause" / "ek second" → pause. "aage badho" / "continue" → resume.
"nahi, dusra wala" / "no, the other one" → reject the current choice. Plus yes/no for confirmations (§6.4).

Sarvam returns Hindi in Devanagari (codemix/hi-IN) or romanized (auto), and short words get misheard
("stop" → "Top."), so matching works on a romanized, punctuation-free form, accepts known mishearings, and
only looks at the start of an utterance (a command like "stop the timer app" during a run is still a stop;
"aaj stop nahi karna" is not, because the phrase must come first).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from voxos_brain.brain.normalizer import transliterate

ControlKind = Literal["stop", "pause", "resume", "reject", "yes", "no"]

# Romanized phrase → kind. Multi-word phrases first when matching (longest match wins).
PHRASES: dict[str, ControlKind] = {
    # stop
    "ruko": "stop", "ruk": "stop", "ruk jao": "stop", "ruko ruko": "stop", "rook": "stop", "roko": "stop",
    "stop": "stop", "top": "stop", "stop it": "stop", "bas": "stop", "bass": "stop", "bus": "stop",
    "bas karo": "stop", "cancel": "stop", "band karo": "stop", "abort": "stop", "rukiye": "stop",
    # pause
    "pause": "pause", "ek second": "pause", "1 second": "pause", "one second": "pause", "ek minute": "pause",
    "1 minute": "pause", "hold on": "pause", "wait": "pause", "thehro": "pause", "zara ruko": "pause",
    # resume
    "aage badho": "resume", "aage badhao": "resume", "continue": "resume", "resume": "resume",
    "chalo": "resume", "go on": "resume", "carry on": "resume", "ho gaya": "resume", "done": "resume",
    # reject the current choice
    "nahi dusra wala": "reject", "nahin dusra wala": "reject", "dusra wala": "reject",
    "doosra wala": "reject",
    "no the other one": "reject", "the other one": "reject", "not this one": "reject",
    # confirmations
    "haan": "yes", "han": "yes", "haa": "yes", "ha": "yes", "ji haan": "yes", "yes": "yes", "yeah": "yes",
    "theek hai": "yes", "thik hai": "yes", "kar do": "yes", "okay": "yes", "ok": "yes", "confirm": "yes",
    "nahi": "no", "nahin": "no", "na": "no", "no": "no", "mat karo": "no", "nope": "no",
}  # fmt: skip
# Devanagari spellings the romanizer doesn't reach exactly.
DEVANAGARI: dict[str, str] = {
    "रुको": "ruko", "रुक": "ruk", "रुक जाओ": "ruk jao", "बस": "bas", "स्टॉप": "stop", "कैंसल": "cancel",
    "पॉज": "pause", "पॉज़": "pause", "एक सेकंड": "ek second", "आगे बढ़ो": "aage badho", "कंटिन्यू": "continue",
    "चलो": "chalo", "हो गया": "ho gaya", "हाँ": "haan", "हां": "haan", "जी हाँ": "ji haan", "ठीक है": "theek hai",
    "नहीं": "nahi", "ना": "na", "मत करो": "mat karo", "दूसरा वाला": "dusra wala",
    "नहीं दूसरा वाला": "nahi dusra wala",
    "बंद करो": "band karo", "कोई नहीं": "koi nahi", "कोई भी नहीं": "koi bhi nahi", "कोई": "koi",
}  # fmt: skip

_ORDERED = sorted(PHRASES, key=lambda p: -len(p.split()))
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


@dataclass(frozen=True)
class ControlMatch:
    kind: ControlKind
    phrase: str


def canonical(text: str) -> str:
    """Lower-case, punctuation-free, Devanagari known phrases mapped, the rest romanized."""
    t = unicodedata.normalize("NFC", text).strip()
    for dev, roman in sorted(DEVANAGARI.items(), key=lambda kv: -len(kv[0])):
        t = t.replace(dev, f" {roman} ")
    t = transliterate(t)
    t = _PUNCT.sub(" ", t.lower().replace("।", " "))
    return " ".join(t.split())


def match(
    text: str, *, allow: frozenset[ControlKind] | None = None, max_extra_words: int = 3
) -> ControlMatch | None:
    """A control phrase at the start of `text`, followed by at most `max_extra_words` other words."""
    words = canonical(text).split()
    if not words:
        return None
    for phrase in _ORDERED:
        pw = phrase.split()
        if words[: len(pw)] == pw and len(words) - len(pw) <= max_extra_words:
            kind = PHRASES[phrase]
            if allow is None or kind in allow:
                return ControlMatch(kind, phrase)
    return None


def is_whole_phrase(text: str) -> ControlMatch | None:
    """Only the phrase itself (the final transcript of a short utterance)."""
    return match(text, max_extra_words=0)
