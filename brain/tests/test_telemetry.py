from __future__ import annotations

import io
import json
import logging
import secrets
from pathlib import Path

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from voxos_brain.ipc.client import BrainClient
from voxos_brain.ipc.server import BrainServer
from voxos_brain.telemetry.logging import JsonFormatter
from voxos_brain.telemetry.tracing import setup_tracing


def test_json_log_lines_are_redacted() -> None:
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(JsonFormatter())
    lg = logging.getLogger("voxos.test.json")
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    lg.info("sending to rahul@acme.in", extra={"pan": "ABCPS1234K", "token": "t0p"})
    line = json.loads(buf.getvalue())
    assert line["msg"] == "sending to [EMAIL]"
    assert line["pan"] == "[PAN]" and line["token"] == "[SECRET]"
    assert line["level"] == "info" and isinstance(line["ts"], int)


async def test_span_per_ipc_message(voxos_home: Path) -> None:
    exporter = InMemorySpanExporter()
    setup_tracing(custom=exporter)
    voxos_home.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    srv = BrainServer(secrets.token_hex(32), voxos_home / "ipc.json")
    await srv.start()
    try:
        async with BrainClient(srv.port, srv._token) as c:
            await c.ping()
    finally:
        await srv.stop()
    assert "ipc.recv health.ping" in [s.name for s in exporter.get_finished_spans()]
