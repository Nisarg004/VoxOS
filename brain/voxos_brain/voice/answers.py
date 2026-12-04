"""Spoken answers to trust moments (PRD §6.4, §6.6): yes/no to a confirmation, an option of a choice,
"done" to a handoff. Matched locally on the final transcript (romanized, like control phrases).

Never guesses toward yes: anything that isn't clearly yes is "unclear" (the question stays open; a timeout or
a click decides). "ruko / stop / cancel" always cancels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from voxos_brain.voice.control import canonical, match

AnswerKind = Literal["yes", "no", "choice", "done", "cancel", "unclear"]


@dataclass(frozen=True)
class Answer:
    kind: AnswerKind
    index: int | None = None  # choice: 0-based option index


def confirm_answer(text: str) -> Answer:
    m = match(text, allow=frozenset({"yes", "no", "stop"}), max_extra_words=2)
    if m is None:
        return Answer("unclear")
    if m.kind == "yes":
        # "haan nahi" / "yes no": contradicting words → unclear, never yes.
        rest = canonical(text).split()[len(m.phrase.split()) :]
        if any(match(w, allow=frozenset({"no", "stop"}), max_extra_words=0) for w in rest):
            return Answer("unclear")
        return Answer("yes")
    return Answer("no" if m.kind == "no" else "cancel")


# Ordinals in English, romanized Hindi and digits. "dusra wala / the other one" = the second option.
ORDINALS: dict[str, int] = {
    "first": 0, "1st": 0, "one": 0, "1": 0, "pehla": 0, "pahla": 0, "pehle": 0, "pehli": 0, "ek": 0,
    "second": 1, "2nd": 1, "two": 1, "2": 1, "dusra": 1, "doosra": 1, "dusri": 1, "doosri": 1,
    "the other one": 1, "other one": 1, "dusra wala": 1, "doosra wala": 1, "nahi dusra wala": 1,
    "no the other one": 1,
    "third": 2, "3rd": 2, "three": 2, "3": 2, "teesra": 2, "tisra": 2, "teesri": 2, "teen": 2,
    "fourth": 3, "4th": 3, "four": 3, "4": 3, "chautha": 3, "chotha": 3, "char": 3,
    "fifth": 4, "5th": 4, "five": 4, "5": 4, "panchva": 4, "paanchva": 4, "paanch": 4,
}  # fmt: skip
_DEV_ORDINALS = {
    "पहला": "pehla", "पहले": "pehle", "पहली": "pehli", "दूसरा": "dusra", "दूसरी": "dusri",
    "तीसरा": "teesra", "तीसरी": "teesri", "चौथा": "chautha", "पांचवा": "panchva", "पाँचवा": "panchva",
}  # fmt: skip
_FILLER = {"wala", "wali", "vala", "vali", "option", "number", "no", "the", "one", "choose", "select", "use",
           "karo", "lo", "le", "lena", "chuno", "please", "nahi", "nahin"}  # fmt: skip
_NONE = {"none", "none of these", "koi nahi", "koi bhi nahi", "inme se koi nahi", "neither"}


def _ordinal(words: list[str]) -> int | None:
    joined = " ".join(words)
    for phrase in sorted(ORDINALS, key=lambda p: -len(p.split())):
        if " " in phrase and (joined == phrase or joined.startswith(phrase + " ")):
            return ORDINALS[phrase]
    content = [w for w in words if w not in _FILLER] or words
    if len(content) <= 2:
        for w in content:
            if w in ORDINALS:
                return ORDINALS[w]
    return None


def choice_answer(text: str, labels: list[str]) -> Answer:
    """An option by ordinal ("doosra", "second", "2") or by its label ("Company"); "none / koi nahi" or a stop
    phrase cancels. The last label may be the "none of these" option; it is never picked by ordinal."""
    raw = text
    for dev, rom in _DEV_ORDINALS.items():
        raw = raw.replace(dev, rom)
    words = canonical(raw).split()
    if not words:
        return Answer("unclear")
    joined = " ".join(words)
    if joined in _NONE or any(joined.startswith(n + " ") for n in _NONE):
        return Answer("cancel")
    if match(raw, allow=frozenset({"stop"}), max_extra_words=1) is not None:
        return Answer("cancel")
    n = _ordinal(words)
    if n is not None and n < len(labels):
        return Answer("choice", n)
    # By label: the option whose canonical label appears in what was said (longest label wins).
    hits = [
        (len(canonical(lab)), i)
        for i, lab in enumerate(labels)
        if canonical(lab) and canonical(lab) in joined
    ]
    if hits:
        return Answer("choice", max(hits)[1])
    return Answer("unclear")


def handoff_answer(text: str) -> Answer:
    words = canonical(text).split()
    if not words:
        return Answer("unclear")
    m = match(text, allow=frozenset({"stop", "resume"}), max_extra_words=2)
    if m is None:
        return Answer("unclear")
    if m.kind == "stop":
        return Answer("cancel")
    # resume phrases: "ho gaya", "done", "continue", "aage badho"
    return Answer("done")
