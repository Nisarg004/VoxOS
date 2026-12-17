"""Reading a planner reply while it streams (ADR-0032, MIGRATE A1).

The planner answers one strict JSON object (`PlanReply`). Streamed, it arrives in pieces; `ReplyStream`
reads them as they come and reports, as soon as each is complete:

- `Field(name, value)`: a top-level field (`intent`, `requests`, `status`, `steps`, …), once its value
  closed;
- `StepStarted(index)`: element `index` of `steps` has begun (so element `index - 1` is not the last one);
- `StepDone(index, value)`: element `index` of `steps` closed (a dict, parsed with `json.loads`).

It is a character scanner over the text received so far: strings and escapes are tracked so braces inside
text don't count. It never guesses: an element is reported only once its closing brace has arrived, and
anything that doesn't look like the expected shape (not an object at the top, `steps` not an array, an
element that is not an object) stops the stream from reporting more (`broken`). The full reply is still
parsed and validated as a whole when the stream ends; this only lets the caller act on the first step
earlier.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Field:
    name: str
    value: Any


@dataclass(frozen=True)
class StepStarted:
    index: int


@dataclass(frozen=True)
class StepDone:
    index: int
    value: dict[str, Any]


Event = Field | StepStarted | StepDone


class ReplyStream:
    def __init__(self, steps_key: str = "steps") -> None:
        self.steps_key = steps_key
        self.text = ""
        self.broken: str | None = None
        self._pos = 0
        self._depth = 0
        self._in_string = False
        self._escape = False
        self._string_start = -1
        self._last_string: str | None = None  # the last complete string at depth 1 (a key candidate)
        self._key: str | None = None  # the top-level key whose value is being read
        self._value_start = -1
        self._step_start = -1
        self._steps_seen = 0

    def feed(self, chunk: str) -> list[Event]:
        """Adds text; returns the events it completed (in order)."""
        if self.broken is not None or not chunk:
            self.text += chunk
            return []
        self.text += chunk
        events: list[Event] = []
        text = self.text
        while self._pos < len(text) and self.broken is None:
            ch = text[self._pos]
            i = self._pos
            self._pos += 1
            if self._in_string:
                if self._escape:
                    self._escape = False
                elif ch == "\\":
                    self._escape = True
                elif ch == '"':
                    self._in_string = False
                    if self._depth == 1 and self._key is None:
                        self._last_string = text[self._string_start + 1 : i]
                continue
            if ch.isspace():
                continue
            if self._key == self.steps_key and self._depth == 2 and ch not in "{,]":
                self.broken = "a step is not an object"
                continue
            if ch == '"':
                self._in_string = True
                self._string_start = i
                continue
            if self._depth == 0:
                if ch == "{":
                    self._depth = 1
                else:
                    self.broken = "the reply is not a JSON object"
                continue
            if self._depth == 1:
                if self._key is None:
                    if ch == ":":
                        if self._last_string is None:
                            self.broken = "a value without a key"
                            continue
                        self._key, self._last_string = self._last_string, None
                        self._value_start = self._pos
                    elif ch == "}":
                        self._depth = 0
                    elif ch != ",":
                        self.broken = f"unexpected {ch!r} between fields"
                    continue
                # Inside a top-level value.
                if ch in "{[":
                    if self._key == self.steps_key and ch != "[":
                        self.broken = "steps is not an array"
                        continue
                    self._depth = 2
                elif ch in ",}":
                    events.append(self._close_value(text[self._value_start : i]))
                    if ch == "}":
                        self._depth = 0
                continue
            # depth >= 2
            if ch in "{[":
                if self._key == self.steps_key and self._depth == 2:
                    if ch != "{":
                        self.broken = "a step is not an object"
                        continue
                    self._step_start = i
                    events.append(StepStarted(self._steps_seen))
                self._depth += 1
            elif ch in "}]":
                self._depth -= 1
                if self._key == self.steps_key and self._depth == 2 and ch == "}":
                    try:
                        value = json.loads(text[self._step_start : i + 1])
                    except json.JSONDecodeError:
                        self.broken = "a step is not valid JSON"
                        continue
                    if not isinstance(value, dict):
                        self.broken = "a step is not an object"
                        continue
                    events.append(StepDone(self._steps_seen, value))
                    self._steps_seen += 1
                elif self._depth == 1:
                    # The top-level array/object value closed; its "," or "}" comes next.
                    pass
        return events

    def _close_value(self, raw: str) -> Event:
        key, self._key = self._key, None
        assert key is not None
        try:
            return Field(key, json.loads(raw))
        except json.JSONDecodeError:
            self.broken = f"field {key!r} is not valid JSON"
            return Field(key, None)
