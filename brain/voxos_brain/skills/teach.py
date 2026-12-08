"""Teach mode, brain side (PRD §7.2, flow E; ADR-0016).

`TeachSession` arms the app's recorder (`teach.record`), collects its `teach.event`s and the user's narration,
and stops it. `Teacher.finish` then compiles the recording, shows the review card (`skill.review`), stores the
reviewed draft (`validating`), asks the user to put the app back where they started, and replays it once in
watch mode (a confirmation before each step). Only a fully verified validation run makes the skill `active`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Protocol

from websockets.asyncio.server import ServerConnection

from voxos_brain.brain.risk import RiskGate, max_risk
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.codec import Message
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.conversation import Conversation
from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind, ConfirmRequest, ReadbackField
from voxos_brain.schemas.generated.ipc.error import ErrorMessage
from voxos_brain.schemas.generated.ipc.skill_review import ReviewParam, ReviewStep, SkillReview
from voxos_brain.schemas.generated.ipc.skill_review_result import SkillReviewOutcome, SkillReviewResult
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent
from voxos_brain.schemas.generated.ipc.teach_record import TeachRecord, TeachRecordAction
from voxos_brain.schemas.generated.ipc.teach_status import TeachStatus
from voxos_brain.schemas.generated.skill import SkillStatus

from .binding import _fill
from .compiler import CompileResult, compile_recording, slug
from .recording import Narration, Recording
from .replay import ReplayResult, SkillReplayer, record_run
from .store import SkillStore

log = logging.getLogger("voxos.skills.teach")

READY_PREFIX = "ready-"  # request ids of "put the app back, then I'll try it" (evals reset the bench there)


class TeachError(Exception):
    """Teach mode could not start or stop (no app, VoxOS itself in front, the recorder refused)."""


class Reviewer(Protocol):
    async def review(self, req: SkillReview, *, task_id: str) -> SkillReviewResult | None:
        """The user's edits, or None (closed / timed out = discard)."""
        ...


class IPCReviewer:
    def __init__(self, server: BrainServer, *, timeout_s: float = 600.0) -> None:
        self.server = server
        self.timeout_s = timeout_s
        self._waiting: dict[str, asyncio.Future[SkillReviewResult]] = {}
        server.on("skill.review.result", self._on_result)

    async def _on_result(self, msg: Message, conn: ServerConnection) -> None:
        assert isinstance(msg.payload, SkillReviewResult)
        fut = self._waiting.get(msg.payload.request_id)
        if fut is not None and not fut.done():
            fut.set_result(msg.payload)

    async def review(self, req: SkillReview, *, task_id: str) -> SkillReviewResult | None:
        fut: asyncio.Future[SkillReviewResult] = asyncio.get_running_loop().create_future()
        self._waiting[req.request_id] = fut
        try:
            await self.server.broadcast("skill.review", req, task_id=task_id)
            return await asyncio.wait_for(fut, (req.timeout_ms or self.timeout_s * 1000) / 1000)
        except TimeoutError:
            return None
        finally:
            self._waiting.pop(req.request_id, None)


class AcceptingReviewer:
    """Saves the draft as compiled (evals; the CLI)."""

    def __init__(self) -> None:
        self.seen: list[SkillReview] = []

    async def review(self, req: SkillReview, *, task_id: str) -> SkillReviewResult | None:
        self.seen.append(req)
        return SkillReviewResult(request_id=req.request_id, outcome=SkillReviewOutcome.save)


def _detail(step: object) -> str:
    from voxos_brain.schemas import Step

    assert isinstance(step, Step)
    a = step.action
    t = a.target.fingerprint if a.target is not None and a.target.fingerprint is not None else None
    name = (t.title or t.label or t.identifier or t.role) if t is not None else None
    if a.type.value in ("set_value", "select_option"):
        return f"{name or 'field'} ← {a.value}"
    if a.type.value == "key_combo":
        return "+".join(a.keys or [])
    return f"{a.type.value.replace('_', ' ')} {name or ''}".strip()


def review_request(result: CompileResult, app_name: str, *, timeout_ms: int = 600_000) -> SkillReview:
    s = result.skill
    return SkillReview(
        request_id=f"rv-{uuid.uuid4().hex[:8]}",
        skill=s.skill,
        title=s.title or s.skill,
        app_name=app_name,
        steps=[
            ReviewStep(
                id=st.id,
                label=st.goal,
                detail=_detail(st),
                risk=st.risk,
                params=result.step_params.get(st.id) or None,
                warning=result.step_warnings.get(st.id),
            )
            for st in s.steps
        ],
        params=[
            ReviewParam(name=p.name, label=p.label, type=p.type.value, example=p.example) for p in s.params
        ],
        warnings=result.warnings or None,
        timeout_ms=timeout_ms,
    )


def apply_review(skill: Skill, r: SkillReviewResult) -> Skill | None:
    """The reviewed draft, or None when discarded (or every step deleted)."""
    if r.outcome != SkillReviewOutcome.save:
        return None
    edits = {e.step_id: e for e in r.edits or []}
    steps = []
    for st in skill.steps:
        e = edits.get(st.id)
        if e is not None and e.delete:
            continue
        upd: dict[str, object] = {}
        if e is not None and e.label and e.label.strip():
            upd["goal"] = e.label.strip()
        if e is not None and e.risky:
            upd["risk"], upd["reversible"] = Risk.high, False
        steps.append(st.model_copy(update=upd) if upd else st)
    if not steps:
        return None
    params = list(skill.params)
    fixed = {n for n in r.fixed_params or [] if any(p.name == n for p in params)}
    if fixed:
        values = {p.name: p.example or "" for p in params if p.name in fixed}
        # Keep the other placeholders as they are while filling the fixed ones.
        keep = {p.name: f"{{{p.name}}}" for p in params if p.name not in fixed}
        from voxos_brain.schemas import Step

        steps = [Step.model_validate(_fill(st.model_dump(mode="json", exclude_none=True), {**keep, **values}))
                 for st in steps]  # fmt: skip
        params = [p for p in params if p.name not in fixed]
    used = {m for st in steps for m in re.findall(r"\{([a-z][a-z0-9_]*)\}", st.model_dump_json())}
    params = [p for p in params if p.name in used]  # a deleted step may take its parameter with it
    title = (r.title or "").strip() or skill.title
    return skill.model_copy(
        update={
            "title": title,
            "skill": slug(title or skill.skill, fallback=skill.skill) if r.title else skill.skill,
            "steps": steps,
            "params": params,
            "fingerprints": {
                k: v for k, v in (skill.fingerprints or {}).items() if any(s.id == k for s in steps)
            },
            "permissions": skill.permissions.model_copy(
                update={"max_risk": max_risk(*(s.risk for s in steps))}
            ),
        }
    )


class TeachSession:
    def __init__(self, server: BrainServer, *, session_id: str | None = None) -> None:
        self.server = server
        self.session_id = session_id or f"teach-{uuid.uuid4().hex[:8]}"
        self.events: list[TeachEvent] = []
        self.narration: list[Narration] = []
        self.bundle_id: str | None = None
        self.app_name: str = ""
        self.recording_ = False
        self.started_ms = 0

    def on_event(self, ev: TeachEvent) -> None:
        if ev.session_id == self.session_id:
            self.events.append(ev)

    def add_narration(self, text: str, t_start_ms: int | None = None, t_end_ms: int | None = None) -> None:
        now = int(time.time() * 1000)
        self.narration.append(Narration(text, t_start_ms or now, t_end_ms or t_start_ms or now))

    async def _record(self, action: TeachRecordAction, bundle_id: str | None) -> TeachStatus:
        msg = await self.server.request(
            "teach.record",
            TeachRecord(session_id=self.session_id, action=action, bundle_id=bundle_id),
            timeout=8,
        )
        if isinstance(msg.payload, ErrorMessage):
            raise TeachError(msg.payload.message)
        assert isinstance(msg.payload, TeachStatus)
        if msg.payload.error:
            raise TeachError(msg.payload.error)
        return msg.payload

    async def start(self, bundle_id: str | None = None) -> TeachStatus:
        st = await self._record(TeachRecordAction.start, bundle_id)
        if not st.recording or not st.bundle_id:
            raise TeachError("the recorder did not start")
        self.bundle_id, self.app_name = st.bundle_id, st.app_name or st.bundle_id
        self.recording_ = True
        self.started_ms = int(time.time() * 1000)
        return st

    async def stop(self, *, drain_s: float = 3.0) -> Recording:
        """Disarms the recorder; waits for the events it says it sent (the last one follows its settle)."""
        expected = None
        if self.recording_:
            self.recording_ = False
            with contextlib.suppress(TeachError, TimeoutError):
                st = await self._record(TeachRecordAction.stop, self.bundle_id)
                expected = st.events
        deadline = time.monotonic() + drain_s
        # Events arrive on the IPC handler; poll briefly rather than wire an Event through it.
        while expected is not None and len(self.events) < expected and time.monotonic() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        return self.recording()

    def recording(self) -> Recording:
        return Recording(
            session_id=self.session_id,
            bundle_id=self.bundle_id or "",
            app_name=self.app_name,
            events=list(self.events),
            narration=list(self.narration),
        )


@dataclass
class TeachOutcome:
    status: str  # active | validating | discarded | empty
    message: str
    skill: Skill | None = None
    compiled: CompileResult | None = None
    validation: ReplayResult | None = None
    warnings: list[str] = field(default_factory=list)


class Teacher:
    def __init__(
        self,
        server: BrainServer,
        store: SkillStore,
        conversation: Conversation,
        reviewer: Reviewer,
        *,
        senses: Senses | None = None,
        risk_gate: RiskGate | None = None,
        preview_ms: int = 250,
    ) -> None:
        self.server = server
        self.store = store
        self.conversation = conversation
        self.reviewer = reviewer
        self.senses = senses
        self.gate = risk_gate or RiskGate()
        self.preview_ms = preview_ms

    async def finish(
        self, rec: Recording, *, title: str | None = None, task_id: str | None = None, validate: bool = True
    ) -> TeachOutcome:
        task_id = task_id or f"t-{uuid.uuid4().hex[:12]}"
        try:
            compiled = compile_recording(rec, title=title, risk_gate=self.gate)
        except ValueError:
            return TeachOutcome(
                "empty", f"I didn't see you do anything in {rec.app_name}, so nothing was saved."
            )
        review = await self.reviewer.review(review_request(compiled, rec.app_name), task_id=task_id)
        skill = apply_review(compiled.skill, review) if review is not None else None
        if skill is None:
            return TeachOutcome("discarded", "Okay, I discarded that recording.", compiled=compiled)
        skill = skill.model_copy(
            update={"skill": self.store.unique_slug(skill.skill), "status": SkillStatus.validating}
        )
        self.store.add(skill)
        out = TeachOutcome("validating", "", skill=skill, compiled=compiled, warnings=compiled.warnings)
        if not validate:
            out.message = f"Saved '{skill.title}'. I'll check it step by step the first time it runs."
            return out
        return await self.validate(skill, task_id=task_id, outcome=out)

    async def validate(
        self, skill: Skill, *, task_id: str, outcome: TeachOutcome | None = None
    ) -> TeachOutcome:
        out = outcome or TeachOutcome("validating", "", skill=skill)
        ready = ConfirmRequest(
            request_id=f"{READY_PREFIX}{uuid.uuid4().hex[:8]}",
            title=f"Put {skill.app.bundle_id} back where you started, then I'll try '{skill.title}' once, "
            "step by step. Ready?",
            kind=ConfirmKind.step,
            risk=skill.permissions.max_risk,
            readback=[ReadbackField(label=p.label or p.name, value=p.example or "") for p in skill.params],
        )
        if not await self.conversation.confirm(ready, task_id=task_id):
            out.message = f"Saved '{skill.title}'. I'll check it step by step the first time it runs."
            return out
        replayer = SkillReplayer(
            self.server,
            self.conversation,
            senses=self.senses,
            risk_gate=self.gate,
            preview_ms=self.preview_ms,
        )
        v = await replayer.run(skill, {}, watch=True, task_id=task_id, defaults_from_examples=True)
        out.validation = v
        if v.ok:
            done = record_run(skill.model_copy(update={"status": SkillStatus.active}), True)
            self.store.update(done)
            out.skill, out.status = done, "active"
            out.message = f"'{skill.title}' works. It's ready to use."
        else:
            self.store.update(record_run(skill, False))
            out.message = (
                f"'{skill.title}' didn't work all the way: {v.error}. It's saved but not active yet."
            )
        return out
