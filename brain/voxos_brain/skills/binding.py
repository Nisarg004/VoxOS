"""Binding a skill's parameters (ADR-0016): `{name}` placeholders in its steps → concrete step contracts.

Values are inserted literally, except inside regex `pattern`s, where they are escaped. Unknown or missing
parameters are errors: a replay never runs with a placeholder left in it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from voxos_brain.schemas import Skill, Step

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


class BindError(ValueError):
    pass


def resolve(
    skill: Skill, values: Mapping[str, str], *, defaults_from_examples: bool = False
) -> dict[str, str]:
    names = [p.name for p in skill.params]
    unknown = sorted(set(values) - set(names))
    if unknown:
        raise BindError(f"unknown parameter(s) for {skill.skill}: {', '.join(unknown)}")
    out: dict[str, str] = {}
    missing: list[str] = []
    for p in skill.params:
        if p.name in values:
            out[p.name] = str(values[p.name])
        elif defaults_from_examples and p.example is not None:
            out[p.name] = p.example
        else:
            missing.append(p.name)
    if missing:
        raise BindError(f"missing parameter(s) for {skill.skill}: {', '.join(missing)}")
    return out


def _fill(obj: Any, values: Mapping[str, str], key: str | None = None) -> Any:
    if isinstance(obj, str):
        esc = key == "pattern"

        def sub(m: re.Match[str]) -> str:
            name = m.group(1)
            if name not in values:
                raise BindError(f"placeholder {{{name}}} has no parameter")
            return re.escape(values[name]) if esc else values[name]

        return PLACEHOLDER.sub(sub, obj)
    if isinstance(obj, dict):
        return {k: _fill(v, values, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_fill(v, values, key) for v in obj]
    return obj


def bind_steps(
    skill: Skill, values: Mapping[str, str], *, defaults_from_examples: bool = False
) -> list[Step]:
    resolved = resolve(skill, values, defaults_from_examples=defaults_from_examples)
    return [
        Step.model_validate(_fill(s.model_dump(mode="json", exclude_none=True), resolved))
        for s in skill.steps
    ]
