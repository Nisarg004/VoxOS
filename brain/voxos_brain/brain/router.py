"""Router (PRD §5.5; ADR-0008): what kind of command is this?

Intents: open_app | open_url | single_action | multi_step | batch | teach | question | control | unknown.

The PRD routes with Laya `choice`. Measured in S6 on labelled commands, the shipped checkpoints are not usable
for this before calibration: laya-multilingual 5/12, vega 4/12, often confidently wrong ("Set category to
Company" → unknown at p 0.99). So, until Laya is calibrated (Phase 8):

1. Deterministic rules decide what they can: control phrases, a bare URL, explicit batch/teach wording.
2. Everything else goes to the planner, which declares the intent in the same call that plans the first round
   (`PlanReply.intent`), and can refuse or ask.
3. Laya still answers the intent question in **shadow mode**: logged (decision log, `shadow=1`), never acted
   on, as calibration data.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import StrEnum

from voxos_brain.brain.background import Background
from voxos_brain.brain.normalizer import Normalized
from voxos_brain.learning.decision_log import Decision as LoggedDecision
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.providers.base import Option, Question, Selector
from voxos_brain.providers.errors import ProviderError


class Intent(StrEnum):
    open_app = "open_app"
    open_url = "open_url"
    single_action = "single_action"
    multi_step = "multi_step"
    batch = "batch"
    teach = "teach"
    question = "question"
    control = "control"
    unknown = "unknown"


PLANNED = {Intent.open_app, Intent.open_url, Intent.single_action, Intent.multi_step, Intent.question}
UNSUPPORTED = {Intent.batch, Intent.teach}  # Phase 6

INTENT_OPTIONS: tuple[Option, ...] = (
    Option(id="open_app", label="Open an app", description="launch or switch to an application"),
    Option(id="open_url", label="Open a website", description="go to a web address or site"),
    Option(id="single_action", label="Do one thing", description="one click, one field, one toggle"),
    Option(
        id="multi_step",
        label="Do several things",
        description="a task with several steps, possibly across screens",
    ),
    Option(
        id="batch", label="Repeat for many rows", description="the same task for every row of a file or list"
    ),
    Option(id="teach", label="Learn a new task", description="the user wants to show how a task is done"),
    Option(id="question", label="Answer a question", description="read something from the screen and tell"),
    Option(id="control", label="Stop, pause or resume", description="control the running task"),
    Option(id="unknown", label="Not a computer task", description="unclear or unrelated request"),
)

_CONTROL = re.compile(
    r"^\s*(stop|cancel|abort|pause|resume|continue|ruko|ruk\s+jao|band\s+karo|bas|chalo|aage\s+badho|"
    r"रुको|रुक\s+जाओ|बंद\s+करो|बस|चलो)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_URL = re.compile(
    r"^\s*(?:open\s+|kholo\s+)?((?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?)\s*(?:kholo)?\s*$", re.I
)
_EVIDENCE = {
    Intent.batch: re.compile(
        r"\b(for\s+(?:each|every)\s+(?:row|line|client|entry|item)|every\s+row|all\s+(?:the\s+)?rows|"
        r"batch|csv|xlsx|spreadsheet|excel|har\s+ek\s+(?:row|line)|sabhi\s+rows?)\b|\.xlsx\b|\.csv\b",
        re.IGNORECASE,
    ),
    Intent.teach: re.compile(
        r"\b(teach\s+you|learn\s+(?:this|how)|i'?ll\s+show\s+you|let\s+me\s+show\s+you|watch\s+me|"
        r"record\s+(?:this|my|what)|sikha(?:ta|ti|unga|ungi|o)|seekho)\b|सीखो|सिखाता",
        re.IGNORECASE,
    ),
}


# Commands that only open Excel or make a new sheet (S23b fast path): not a batch. Anything that also talks
# about rows, clients, importing or filling stays a batch (refused until batch by voice exists).
_APP_ONLY = re.compile(
    r"^\s*(?:(?:open|launch|start)\s+(?:microsoft\s+|ms\s+)?excel|(?:microsoft\s+)?excel\s+(?:kholo|khol\s+do)"
    r"|(?:open|create|make|start)?\s*(?:a\s+)?(?:new|naya|nayi|blank)\s+(?:excel\s+)?(?:sheet|spreadsheet|workbook)"
    r"(?:\s+in\s+excel)?|excel\s+(?:mein|me|में)\s+(?:naya|nayi|new)\s+(?:sheet|workbook|spreadsheet|file)"
    r"(?:\s+(?:kholo|banao|bana\s+do))?(?:\s+(?:aur|and)\s+(?:likho|write)\s+.+)?"
    r"|(?:open\s+a\s+)?new\s+spreadsheet\s+in\s+excel)\s*[.!]?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Route:
    intent: Intent
    source: str  # "rule" | "planner" (decided by the planner's first round) | "user"

    @property
    def deferred(self) -> bool:
        return self.source == "planner"


class Router:
    def __init__(self, selector: Selector | None, decisions: DecisionLog | None = None) -> None:
        self.selector = selector
        self.decisions = decisions
        self.background = Background()  # Laya's intent answer is shadow-only: never awaited (ADR-0022)

    async def drain(self) -> None:
        await self.background.drain()

    @staticmethod
    def rules(cmd: Normalized) -> Intent | None:
        if _CONTROL.match(cmd.original):
            return Intent.control
        if _URL.match(cmd.original):
            return Intent.open_url
        for intent, rx in _EVIDENCE.items():
            if rx.search(cmd.original):
                if intent == Intent.batch and _APP_ONLY.match(cmd.original):
                    continue
                return intent
        return None

    async def route(self, cmd: Normalized, *, task_id: str | None = None) -> Route:
        rule = self.rules(cmd)
        if self.selector is not None and self.decisions is not None:
            self.background.spawn(self._shadow(cmd, task_id), "intent shadow")
        if rule is not None:
            return Route(rule, "rule")
        return Route(Intent.multi_step, "planner")

    async def _shadow(self, cmd: Normalized, task_id: str | None) -> None:
        """Laya's intent decision, logged for calibration and never acted on (ADR-0008)."""
        if self.selector is None or self.decisions is None:
            return
        q = Question(
            type="choice",
            instructions="What kind of request is this command to a computer assistant?",
            options=INTENT_OPTIONS,
        )
        state = f"Command: {cmd.original}"
        t0 = time.perf_counter()
        try:
            res = await self.selector.decide(state, {"intent": q})
        except ProviderError:
            return
        d = res.answers["intent"]
        self.decisions.record(
            LoggedDecision(
                question_type="choice",
                question=q.instructions,
                options=[o.model_dump() for o in q.options],
                probabilities=d.probabilities or {},
                provider=d.provider,
                chosen=d.choice,
                state_summary={"state": state, "kind": "intent"},
                task_id=task_id,
                latency_ms=(time.perf_counter() - t0) * 1000,
                shadow=True,
            )
        )
