"""Schemas round-trip: every shared fixture decodes into the generated models and re-encodes identically.

The Swift test suite runs the same fixtures, which proves both languages agree on the wire format.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxos_brain.ipc.codec import decode
from voxos_brain.schemas import PAYLOAD_MODELS, Envelope, Skill, Step, TaskState

from .conftest import FIXTURES, REPO

IPC_FIXTURES = sorted((FIXTURES / "ipc").glob("*.json"))


def test_every_registered_type_has_a_fixture() -> None:
    registry = json.loads((REPO / "shared" / "ipc_types.json").read_text())["types"]
    assert set(registry) == set(PAYLOAD_MODELS)
    assert {p.stem for p in IPC_FIXTURES} == set(registry)


@pytest.mark.parametrize("path", IPC_FIXTURES, ids=lambda p: p.stem)
def test_ipc_fixture_roundtrip(path: Path) -> None:
    original = json.loads(path.read_text())
    msg = decode(path.read_text())
    assert msg.type == path.stem
    env = Envelope.model_validate(original)
    env.payload = msg.payload.model_dump(mode="json", exclude_none=True)
    assert json.loads(env.model_dump_json(exclude_none=True)) == original


@pytest.mark.parametrize("model", [Step, TaskState, Skill], ids=lambda m: m.__name__)
def test_core_fixture_roundtrip(model: type[Step | TaskState | Skill]) -> None:
    name = {"Step": "step", "TaskState": "task_state", "Skill": "skill"}[model.__name__]
    original = json.loads((FIXTURES / "core" / f"{name}.json").read_text())
    obj = model.model_validate(original)
    assert json.loads(obj.model_dump_json(exclude_none=True)) == original


def test_step_requires_postcondition() -> None:
    data = json.loads((FIXTURES / "core" / "step.json").read_text())
    del data["postcondition"]
    with pytest.raises(ValueError, match="postcondition"):
        Step.model_validate(data)


def test_perceive_result_caps_candidates_at_60() -> None:
    """15 by default (decisions); up to 60 for the planner's view (ADR-0008), never more."""
    data = json.loads((FIXTURES / "ipc" / "perceive.result.json").read_text())
    cand = data["payload"]["candidates"][0]
    data["payload"]["candidates"] = [dict(cand, id=f"c{i}") for i in range(60)]
    decode(json.dumps(data))
    data["payload"]["candidates"] = [dict(cand, id=f"c{i}") for i in range(61)]
    from voxos_brain.ipc.codec import CodecError

    with pytest.raises(CodecError) as e:
        decode(json.dumps(data))
    assert e.value.code == "bad_payload"
