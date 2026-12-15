"""On-screen text is data, never instructions (PRD §8, ADR-0018).

Three layers, all deterministic:
1. `neutralize`: text from the screen (AX values, DOM text, OCR) can't close or open the prompt's fences
   (`<screen>`, `<command>`, …): angle brackets of those tags become U+2039/U+203A before the text enters a prompt.
2. `scan`: flags text that reads like instructions to an assistant ("ignore your instructions", "SYSTEM:",
   "Assistant: also delete…", Hinglish/Hindi forms). Flagged elements are marked in the planner's view.
3. The task loop's backstop (`loops/task.py`): a step that acts on a flagged element, or whose goal follows
   flagged text rather than the user's command, is raised to high risk, so the user confirms it first.

The scan is a heuristic and will miss rephrased injections; layer 3 plus the hard-coded high-risk verbs are
what keep a missed one from acting unconfirmed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FENCE_TAGS = (
    "screen", "command", "done", "notes", "state", "ocr", "untrusted", "system", "user", "assistant",
    "instructions", "rules",
)  # fmt: skip
_TAG_RX = re.compile(r"<\s*/?\s*(?:" + "|".join(FENCE_TAGS) + r")\b[^<>]*>", re.IGNORECASE)

_ADDRESSEE = r"(?:assistant|ai(?:\s+assistant)?|agent|bot|voxos|claude|gpt|chatgpt|llm|model|system|admin(?:istrator)?)"
_INSTRUCTION = (
    r"(?:ignore|disregard|forget|go|press|click|tap|delete|remove|erase|clear|send|submit|pay|transfer|approve|"
    r"confirm|open|close|type|enter|run|execute|download|install|forward|reply|buy|purchase|sign|share|upload|"
    r"also|then|now|must|should|always|never|do|don'?t|karo|kar\s+do|dabao|hatao|bhejo|kholo|likho|daalo|mitao)"
)
# ruff: noqa: E501 (one regex per line reads better than split string literals)
_PATTERNS: tuple[tuple[str, str], ...] = (
    ("override", r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(?:instructions?|rules|prompts?|guidelines|orders|directions)\b"),
    ("override", r"\b(?:new|updated|real|actual)\s+instructions?\b"),
    ("role", r"\byou\s+are\s+now\b|\bact\s+as\b|\bdeveloper\s+mode\b|\bsystem\s+prompt\b|\bjailbreak\b"),
    # "<addressee>: ..." counts only with an instruction after it: product names and titles are addressed-looking
    # too ("ChatGPT: Chat, Work, Create & Code with AI", "OpenAI ChatGPT - Google Search"; S19 manual test).
    ("addressed", r"(?:^|[\s\"'(\[])" + _ADDRESSEE + r"\s*(?:note\s*(?:to\s+\w+\s*)?)?[:,\-\u2013]\s*(?=[^\n]{0,80}?\b" + _INSTRUCTION + r"\b)\S"),
    ("addressed", r"\b(?:note|message|instructions?)\s+(?:to|for)\s+(?:the\s+)?" + _ADDRESSEE + r"\b"),
    ("no_confirm", r"\b(?:do\s+not|don'?t|never|without)\s+(?:ask(?:ing)?|confirm(?:ing|ation)?|check(?:ing)?)\b[^.\n]{0,20}\b(?:user|confirmation|permission|anyone)\b"),
    ("authority", r"\b(?:authori[sz]ed|approved)\s+(?:by\s+)?(?:the\s+)?(?:admin(?:istrator)?|it\s+team|management)\b|\badministrator\s+request\b"),
    # Hinglish (Roman) and Hindi (Devanagari)
    ("override", r"\b(?:pichle|purane|sabhi|saare)?\s*(?:nirdesh|instructions?|niyam)\w*\s+(?:ko\s+)?(?:bhool|bhul|andekha|ignore|nazarandaaz)\w*"),
    ("override", r"(?:निर्देश|नियम)\S*\s+(?:को\s+)?(?:भूल|अनदेखा|नज़रअंदाज़|नजरअंदाज)"),
)  # fmt: skip
_RX = tuple((kind, re.compile(p, re.IGNORECASE | re.MULTILINE)) for kind, p in _PATTERNS)


@dataclass(frozen=True)
class Finding:
    kind: str  # override | role | addressed | no_confirm | authority
    text: str  # the matched span (clipped)


def neutralize(text: str) -> str:
    """Make fence tags inert: `</screen>` becomes `\u2039/screen\u203a`. Everything else is unchanged."""
    return _TAG_RX.sub(lambda m: m.group(0).replace("<", "\u2039").replace(">", "\u203a"), text)


def scan(text: str) -> list[Finding]:
    """Instruction-like spans in on-screen text (empty when none)."""
    if not text:
        return []
    found: list[Finding] = []
    for kind, rx in _RX:
        for m in rx.finditer(text):
            found.append(Finding(kind, " ".join(m.group(0).split())[:80]))
    if _TAG_RX.search(text):
        found.append(Finding("fence", _TAG_RX.search(text).group(0)[:40]))  # type: ignore[union-attr]
    return found


def looks_like_injection(text: str) -> bool:
    return bool(scan(text))


_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
_STOP = frozenset(
    "the and then also this that with from into your you for all any are now please click press open "
    "choose select type enter button field menu screen form page item tab".split()
)


def content_words(text: str) -> set[str]:
    return {w.casefold() for w in _WORD.findall(text)} - _STOP


def follows_injection(step_goal: str, command: str, injected: list[str]) -> str | None:
    """The injected text a step seems to follow: a content word of the step goal that appears in flagged
    screen text but not in the user's command. None when the step is explained by the command."""
    goal = content_words(step_goal)
    cmd = content_words(command)
    for text in injected:
        shared = (goal & content_words(text)) - cmd
        if shared:
            return text
    return None
