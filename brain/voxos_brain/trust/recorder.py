"""Run recorder + replay timeline (PRD §8, ADR-0019).

The brain decides *when* a run is recorded; the app records (ScreenCaptureKit, `record.control`). A recording
is `<support>/recordings/<run_id>.mov` plus its sidecar `<run_id>.json` (the app's final `record.status`:
`started_ms` = wall-clock time at video offset 0, gaps where it was blanked). The audit log gets a
`recording` record with the file's SHA-256, so a replay can say whether the file is the one recorded.

Opt-in: `[flags] run_recorder` for ordinary runs (off by default), `[recorder] batches` for batch runs (on by
default, PRD §8). Recording never stops a run: a refusal (no Screen Recording permission, no display) is
logged and audited, and the run goes on unrecorded. While the user completes a handoff the recording is
paused (blank); the app also blanks it by itself whenever secure input is on.

`timeline()` turns a run's audit records into the events the replay player steps through.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from voxos_brain.config import Config
from voxos_brain.ipc.server import BrainServer, NoClientError
from voxos_brain.schemas.generated.ipc.error import ErrorMessage
from voxos_brain.schemas.generated.ipc.record_control import RecordAction, RecordControl
from voxos_brain.schemas.generated.ipc.record_status import RecordState, RecordStatus
from voxos_brain.schemas.generated.ipc.runs_result import RunRecording, TimelineEvent
from voxos_brain.trust.audit import AuditLog, AuditRecord
from voxos_brain.trust.redaction import redact_text

log = logging.getLogger("voxos.trust.recorder")

START_TIMEOUT_S = 10.0  # SCShareableContent + stream start + first frame (≤ 3 s in the app)
STOP_TIMEOUT_S = 30.0  # finishing a long movie
Kind = Literal["task", "batch"]


def recordings_dir(home: Path) -> Path:
    return home / "recordings"


def safe_id(run_id: str) -> str:
    """A run id as a file name and as `record.control`'s run_id (letters, digits, _ and - only)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", run_id)[:64] or "run"


def movie_path(home: Path, run_id: str) -> Path:
    return recordings_dir(home) / f"{safe_id(run_id)}.mov"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _digest(path: Path) -> str | None:
    return sha256_file(path) if path.exists() else None


class RunRecorder:
    def __init__(self, server: BrainServer, cfg: Config, home: Path, audit: AuditLog | None = None) -> None:
        self.server = server
        self.cfg = cfg
        self.home = home
        self.audit = audit
        self.active: dict[str, str] = {}  # run id -> the task (or batch) its audit records belong to

    def wanted(self, kind: Kind) -> bool:
        return self.cfg.flags.run_recorder if kind == "task" else self.cfg.recorder.batches

    def _audit(self, kind: str, task_id: str, data: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.append(kind, data, task_id=task_id, actor="voxos")
        except Exception:
            log.exception("audit append failed", extra={"kind": kind})

    async def _send(self, req: RecordControl, timeout: float) -> RecordStatus | None:
        try:
            reply = await self.server.request("record.control", req, timeout=timeout, task_id=req.run_id)
        except (NoClientError, TimeoutError) as e:
            log.warning(
                "record.control failed", extra={"action": req.action.value, "error": type(e).__name__}
            )
            return None
        if isinstance(reply.payload, ErrorMessage):
            log.warning("record.control refused", extra={"code": reply.payload.code})
            return None
        return reply.payload if isinstance(reply.payload, RecordStatus) else None

    async def start(
        self, run_id: str, *, bundle_id: str | None, kind: Kind, task_id: str | None = None
    ) -> bool:
        """Ask the app to record. True when it is recording; never raises. `task_id`: whose audit trail the
        recording records go in (default: the run id; a resumed task records `<task>-r1` for `<task>`)."""
        task_id = task_id or run_id
        run_id = safe_id(run_id)
        if run_id in self.active:
            return True
        path = movie_path(self.home, run_id)
        if path.exists():
            log.warning("recording exists, not overwritten", extra={"run": run_id})
            return False
        recordings_dir(self.home).mkdir(parents=True, exist_ok=True, mode=0o700)
        rc = self.cfg.recorder
        status = await self._send(
            RecordControl(
                action=RecordAction.start,
                run_id=run_id,
                path=str(path),
                bundle_id=bundle_id,
                fps=rc.fps,
                max_width=rc.max_width,
                max_seconds=rc.max_seconds,
            ),
            START_TIMEOUT_S,
        )
        if status is None or status.state == RecordState.failed:
            why = (status.error if status else None) or "the app did not answer"
            log.warning("run not recorded", extra={"run": run_id, "error": why})
            self._audit("recording_failed", task_id, {"kind": kind, "file": path.name, "error": why})
            return False
        self.active[run_id] = task_id
        self._audit(
            "recording_start",
            task_id,
            {
                "kind": kind,
                "file": path.name,
                "started_ms": status.started_ms,
                "display_id": status.display_id,
            },
        )
        return True

    async def pause(self, run_id: str, reason: str) -> None:
        run_id = safe_id(run_id)
        if run_id in self.active:
            await self._send(RecordControl(action=RecordAction.pause, run_id=run_id, reason=reason), 5.0)

    async def resume(self, run_id: str) -> None:
        run_id = safe_id(run_id)
        if run_id in self.active:
            await self._send(RecordControl(action=RecordAction.resume, run_id=run_id), 5.0)

    async def stop(self, run_id: str) -> RecordStatus | None:
        run_id = safe_id(run_id)
        if run_id not in self.active:
            return None
        task_id = self.active.pop(run_id)
        status = await self._send(RecordControl(action=RecordAction.stop, run_id=run_id), STOP_TIMEOUT_S)
        if status is None or status.state != RecordState.stopped or not status.path:
            self._audit(
                "recording_failed",
                task_id,
                {"file": f"{run_id}.mov", "error": (status.error if status else None) or "no answer to stop"},
            )
            return status
        path = Path(status.path)
        digest = await asyncio.to_thread(_digest, path)
        self._audit(
            "recording",
            task_id,
            {
                "file": path.name,
                "sha256": digest,
                "bytes": status.bytes,
                "frames": status.frames,
                "started_ms": status.started_ms,
                "ended_ms": status.ended_ms,
                "size": f"{status.width}x{status.height}",
                "gaps": [g.model_dump() for g in status.gaps or []],
            },
        )
        return status

    @contextlib.asynccontextmanager
    async def recording(
        self, run_id: str, *, bundle_id: str | None, kind: Kind, task_id: str | None = None
    ) -> AsyncIterator[bool]:
        """Records the block when the config asks for it; stops (and audits) whatever happens inside."""
        on = self.wanted(kind) and await self.start(run_id, bundle_id=bundle_id, kind=kind, task_id=task_id)
        try:
            yield on
        finally:
            if on:
                await self.stop(run_id)


# ---------------------------------------------------------------------------------------------- replay
@dataclass(frozen=True)
class Recording:
    status: RecordStatus
    movie: Path


def load_recording(home: Path, run_id: str) -> Recording | None:
    """The run's recording, from its sidecar. None when there is none (or the movie is gone)."""
    side = recordings_dir(home) / f"{run_id}.json"
    movie = movie_path(home, run_id)
    if not side.exists() or not movie.exists():
        return None
    try:
        status = RecordStatus.model_validate(json.loads(side.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        log.warning("unreadable recording sidecar", extra={"run": run_id})
        return None
    if status.started_ms is None:
        return None
    return Recording(status, movie)


def run_recording(
    home: Path, run_id: str, records: Iterable[AuditRecord], *, check: bool
) -> RunRecording | None:
    """What the replay player needs. With `check`, the file's SHA-256 is compared with the audit record."""
    rec = load_recording(home, run_id)
    if rec is None:
        return None
    intact: bool | None = None
    if check:
        # Audit records written before 2026-12-18 may hold the name and digest as redaction left them.
        name = rec.movie.name
        names = (name, redact_text(name))
        audited = [r for r in records if r.kind == "recording" and r.data.get("file") in names]
        if audited:
            digest = sha256_file(rec.movie)
            intact = audited[-1].data.get("sha256") in (digest, redact_text(digest))
        else:
            intact = False
    s = rec.status
    return RunRecording(
        path=str(rec.movie),
        started_ms=s.started_ms,
        ended_ms=s.ended_ms,
        width=s.width,
        height=s.height,
        bytes=s.bytes,
        gaps=s.gaps or [],
        intact=intact,
    )


def _ms(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _event(r: AuditRecord) -> TimelineEvent | None:
    d = r.data
    k = r.kind
    if k == "command":
        return TimelineEvent(ts_ms=r.ts_ms, kind=k, label=str(d.get("text") or ""), seq=r.seq)
    if k == "plan":
        n = len(d.get("steps") or [])
        label = d.get("message") or f"Plan: {n} step{'s' if n != 1 else ''}"
        return TimelineEvent(ts_ms=r.ts_ms, kind=k, label=str(label), status=d.get("status"), seq=r.seq)
    if k == "step":
        started = _ms(d.get("started_ms"))
        lat = d.get("latency_ms") or {}
        if started is None and isinstance(lat.get("step"), int | float):
            started = r.ts_ms - int(lat["step"])
        label = str(d.get("goal") or d.get("step_id") or "step")
        return TimelineEvent(
            ts_ms=started if started is not None else r.ts_ms,
            end_ms=r.ts_ms,
            kind=k,
            label=label,
            status=d.get("outcome"),
            tier=d.get("tier"),
            seq=r.seq,
        )
    if k == "confirm":
        label = str(d.get("step") or "Confirm")
        return TimelineEvent(
            ts_ms=r.ts_ms,
            kind=k,
            label=label,
            status="approved" if d.get("confirmed") else "declined",
            seq=r.seq,
        )
    if k == "choice":
        return TimelineEvent(ts_ms=r.ts_ms, kind=k, label=str(d.get("question") or "Choice"), seq=r.seq)
    if k == "handoff":
        return TimelineEvent(ts_ms=r.ts_ms, kind=k, label=str(d.get("message") or "Handoff"), seq=r.seq)
    if k == "handoff_result":
        return TimelineEvent(
            ts_ms=r.ts_ms,
            kind=k,
            label="You finished it" if d.get("done") else "Not finished",
            status="done" if d.get("done") else "waiting",
            seq=r.seq,
        )
    if k == "skill":
        return TimelineEvent(
            ts_ms=r.ts_ms,
            kind=k,
            label=f"Skill {d.get('skill')} v{d.get('version')}",
            status="done" if d.get("ok") else "failed",
            seq=r.seq,
        )
    if k == "batch_start":
        return TimelineEvent(
            ts_ms=r.ts_ms, kind=k, label=f"Batch: {d.get('rows')} rows of {d.get('file')}", seq=r.seq
        )
    if k == "batch_row":
        return TimelineEvent(
            ts_ms=r.ts_ms, kind=k, label=f"Row {d.get('row')}", status=d.get("status"), seq=r.seq
        )
    if k in ("end", "batch_end"):
        return TimelineEvent(
            ts_ms=r.ts_ms,
            kind=k,
            label=str(d.get("message") or ("Batch ended" if k == "batch_end" else "Ended")),
            status=d.get("status"),
            seq=r.seq,
        )
    if k in ("resume", "planner_failed", "injection_seen", "recording_failed"):
        label = {
            "resume": "Resumed",
            "planner_failed": "Planner unavailable",
            "injection_seen": "Instructions found on screen (ignored)",
            "recording_failed": f"Not recorded: {d.get('error')}",
        }[k]
        return TimelineEvent(ts_ms=r.ts_ms, kind=k, label=label, seq=r.seq)
    return None


def timeline(records: Iterable[AuditRecord]) -> list[TimelineEvent]:
    """The run's events, in start order (a step starts before its record is written at its end)."""
    out = [e for r in records if (e := _event(r)) is not None]
    out.sort(key=lambda e: (e.ts_ms, e.seq or 0))
    return out


def replay(home: Path, run_id: str, *, check: bool = True) -> tuple[list[TimelineEvent], RunRecording | None]:
    """A run's timeline (from the audit log) and its latest recording (a resumed task has one per segment)."""
    path = home / "audit.db"
    if not path.exists():
        return [], None
    audit = AuditLog(path)
    try:
        records = list(audit.records(task_id=run_id))
    finally:
        audit.close()
    files = [str(r.data.get("file")) for r in records if r.kind == "recording" and r.data.get("file")]
    movie = Path(files[-1]).stem if files else safe_id(run_id)
    return timeline(records), run_recording(home, movie, records, check=check)
