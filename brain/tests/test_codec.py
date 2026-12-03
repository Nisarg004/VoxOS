from __future__ import annotations

import json

import pytest

from voxos_brain.ipc.codec import CodecError, decode, encode
from voxos_brain.schemas.generated.ipc.health_ping import HealthPing


def test_encode_decode() -> None:
    raw = encode("health.ping", HealthPing(seq=3), task_id="t1")
    data = json.loads(raw)
    assert data["type"] == "health.ping" and data["task_id"] == "t1"
    assert "step_id" not in data and "reply_to" not in data  # no nulls on the wire
    assert isinstance(data["ts"], int) and len(data["id"]) == 36
    msg = decode(raw)
    assert msg.payload == HealthPing(seq=3)


def test_encode_rejects_wrong_payload_type() -> None:
    with pytest.raises(TypeError):
        encode("health.pong", HealthPing(seq=1))


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("{nope", "bad_json"),
        ('{"id": "x", "type": "health.ping"}', "bad_envelope"),
        ('{"id": "x", "type": "foo.bar", "ts": 1, "payload": {}}', "unknown_type"),
        ('{"id": "x", "type": "health.ping", "ts": 1, "payload": {"seq": "a"}}', "bad_payload"),
        ('{"id": "x", "type": "health.ping", "ts": 1, "payload": {"seq": 1, "extra": 2}}', "bad_payload"),
    ],
)
def test_decode_errors(raw: str, code: str) -> None:
    with pytest.raises(CodecError) as e:
        decode(raw)
    assert e.value.code == code
