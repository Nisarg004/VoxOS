"""ReplyStream: a planner reply read while it streams (ADR-0032)."""

from __future__ import annotations

import json
import random
from typing import Any

import pytest

from voxos_brain.brain.plan_stream import Field, ReplyStream, StepDone, StepStarted

REPLY: dict[str, Any] = {
    "intent": "multi_step",
    "requests": ["fill the name {and} save"],
    "status": "act",
    "message": None,
    "options": None,
    "steps": [
        {
            "goal": 'Type "Asha {1}" into Name',
            "action": "set_value",
            "target": "c1",
            "value": 'Asha {1} \\ "q" ]}',
            "keys": None,
            "expect": {"type": "element_value_equals", "target": "c1", "value": "Asha"},
            "risk": "low",
            "reversible": True,
        },
        {
            "goal": "Save",
            "action": "click",
            "target": "c2",
            "expect": {"type": "screen_changed"},
            "risk": "low",
        },
    ],
    "finished_after_steps": True,
    "goal_check": [{"type": "element_exists", "text": "Saved:"}],
}


def run(chunks: list[str]) -> list[object]:
    s = ReplyStream()
    events: list[object] = []
    for c in chunks:
        events += s.feed(c)
    assert s.broken is None, s.broken
    return events


def expected() -> list[object]:
    return [
        Field("intent", "multi_step"),
        Field("requests", REPLY["requests"]),
        Field("status", "act"),
        Field("message", None),
        Field("options", None),
        StepStarted(0),
        StepDone(0, REPLY["steps"][0]),
        StepStarted(1),
        StepDone(1, REPLY["steps"][1]),
        Field("steps", REPLY["steps"]),
        Field("finished_after_steps", True),
        Field("goal_check", REPLY["goal_check"]),
    ]


@pytest.mark.parametrize("indent", [None, 2])
def test_whole_reply(indent: int | None) -> None:
    assert run([json.dumps(REPLY, indent=indent)]) == expected()


def test_one_character_at_a_time() -> None:
    assert run(list(json.dumps(REPLY))) == expected()


@pytest.mark.parametrize("seed", range(20))
def test_random_chunks(seed: int) -> None:
    text = json.dumps(REPLY, ensure_ascii=False)
    rng = random.Random(seed)
    cuts = sorted(rng.sample(range(1, len(text)), 15))
    chunks = [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)], strict=True)]
    assert run(chunks) == expected()


def test_a_step_is_reported_only_once_closed() -> None:
    text = json.dumps(REPLY)
    cut = text.index('"Save"')  # inside the second step
    s = ReplyStream()
    events = s.feed(text[:cut])
    assert StepDone(0, REPLY["steps"][0]) in events and StepStarted(1) in events
    assert not any(isinstance(e, StepDone) and e.index == 1 for e in events)


@pytest.mark.parametrize(
    "bad",
    ['["not", "an object"]', '{"steps": {"goal": "x"}}', '{"steps": [1, 2]}', '{"status": act}'],
)
def test_odd_shapes_stop_reporting(bad: str) -> None:
    s = ReplyStream()
    events = s.feed(bad)
    assert s.broken is not None
    assert not any(isinstance(e, StepDone) for e in events)
    assert s.feed('{"more": 1}') == [] and s.text.endswith('{"more": 1}')
