"""Encode/decode IPC envelopes and validate payloads against the generated registry."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from voxos_brain.schemas import PAYLOAD_MODELS, Envelope


class CodecError(Exception):
    """code: bad_json | bad_envelope | unknown_type | bad_payload (docs/IPC.md)."""

    def __init__(self, code: str, message: str, ref_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.ref_id = ref_id


@dataclass(frozen=True)
class Message:
    envelope: Envelope
    payload: BaseModel

    @property
    def type(self) -> str:
        return self.envelope.type

    @property
    def id(self) -> str:
        return self.envelope.id


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def decode(raw: str | bytes) -> Message:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise CodecError("bad_json", f"invalid JSON: {e.msg if hasattr(e, 'msg') else e}") from None
    ref = data.get("id") if isinstance(data, dict) and isinstance(data.get("id"), str) else None
    try:
        env = Envelope.model_validate(data)
    except ValidationError as e:
        raise CodecError("bad_envelope", _short(e), ref) from None
    model = PAYLOAD_MODELS.get(env.type)
    if model is None:
        raise CodecError("unknown_type", f"no schema for type {env.type!r}", env.id)
    try:
        payload = model.model_validate(env.payload)
    except ValidationError as e:
        raise CodecError("bad_payload", _short(e), env.id) from None
    return Message(env, payload)


def encode(
    type_: str,
    payload: BaseModel | dict[str, Any],
    *,
    reply_to: str | None = None,
    task_id: str | None = None,
    step_id: str | None = None,
) -> str:
    model = PAYLOAD_MODELS.get(type_)
    if model is None:
        raise CodecError("unknown_type", f"no schema for type {type_!r}")
    if isinstance(payload, dict):
        payload = model.model_validate(payload)
    elif not isinstance(payload, model):
        raise TypeError(f"{type_} expects {model.__name__}, got {type(payload).__name__}")
    env = Envelope(
        id=str(uuid.uuid4()),
        type=type_,
        ts=now_ms(),
        task_id=task_id,
        step_id=step_id,
        reply_to=reply_to,
        payload=payload.model_dump(mode="json", exclude_none=True),
    )
    return env.model_dump_json(exclude_none=True)


def _short(e: ValidationError) -> str:
    errs = e.errors()[:3]
    return "; ".join(f"{'.'.join(map(str, x['loc'])) or '<root>'}: {x['msg']}" for x in errs)
