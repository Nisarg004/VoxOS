"""Structured JSON logging to stderr (and optionally a file), with redaction on every record.

stdout is reserved for the IPC READY line (docs/IPC.md), so logs must never go there.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from voxos_brain.trust.redaction import redact

_RESERVED = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": round(record.created * 1000),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = {k: v for k, v in record.__dict__.items() if k not in _RESERVED and not k.startswith("_")}
        data.update(extra)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(redact(data), ensure_ascii=False, default=str)


def setup_logging(level: str = "info", log_file: Path | None = None) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level.upper())
    fmt = JsonFormatter()
    fmt.converter = time.gmtime
    err = logging.StreamHandler(sys.stderr)
    err.setFormatter(fmt)
    root.addHandler(err)
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(
            log_file, encoding="utf-8"
        )  # mode "a": O_APPEND (retention rewrites in place)
        log_file.chmod(0o600)  # private to the user, like every other store (PRD §8)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    # websockets logs every handshake at INFO; keep it quiet unless debugging.
    logging.getLogger("websockets").setLevel(logging.WARNING)
