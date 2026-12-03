"""Oracle executor: drives the bench directly through /__bench/oracle.

It tests the harness and the benches, not VoxOS. Its metrics are never reported as VoxOS results.
"""

from __future__ import annotations

import re
import time
from typing import Any

from ..assertions import _MISSING, resolve
from ..bench import BenchClient, BenchError
from ..models import Case
from . import ExecResult, SkipCase

_TEMPLATE = re.compile(r"\{([^{}]+)\}")


def _lookup(state: dict[str, Any], path: str) -> Any:
    value = resolve(state, path)
    if value is _MISSING:
        raise BenchError(f"{path!r} not in bench state")
    return value


def _render(template: str, state: dict[str, Any]) -> str:
    """Fill `{dotted.path}` placeholders from bench state, e.g. row_{portal.visible_rows.0}_file."""
    return _TEMPLATE.sub(lambda m: str(_lookup(state, m.group(1))), template)


class OracleExecutor:
    name = "oracle"

    def execute(self, case: Case, bench: BenchClient) -> ExecResult:
        if not case.oracle:
            raise SkipCase("case has no oracle script")
        res = ExecResult()
        lat: list[float] = []
        for step in case.oracle:
            if res.steps_taken >= case.max_steps:
                res.error = f"max_steps ({case.max_steps}) reached"
                break
            t0 = time.perf_counter()
            try:
                value, body = None, step.body()
                if step.value_from or (step.id and "{" in step.id):
                    state = bench.state().get("state", {})
                    if step.value_from:
                        value = _lookup(state, step.value_from)
                    if step.id and "{" in step.id:
                        body["id"] = _render(step.id, state)
                if value is not None:
                    body["value"] = value
                before = res.extra.setdefault("last_seq", 0)
                snap = bench.oracle(body)
                new = [int(e.get("seq", 0)) for e in snap.get("events", []) if int(e.get("seq", 0)) > before]
                if new:
                    res.extra["last_seq"] = max(new)
                if step.as_user:
                    res.user_seqs.update(new)
            except BenchError as e:
                res.error = str(e)
                break
            finally:
                lat.append((time.perf_counter() - t0) * 1000)
            res.steps_taken += 1
        res.stage_latency_ms["oracle_step"] = lat
        return res
