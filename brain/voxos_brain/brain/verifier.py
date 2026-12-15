"""Verifier (PRD §5.2, §5.5): evaluates pre/postconditions against fresh state.

Deterministic types only in Phase 1. Screen facts come from the app (`perceive.request` with `locate`,
settled); files are read here; the clipboard is read by the app (`act.execute read` with value "clipboard").
`ocr_text_contains` and `vlm_judgement` need the vision tier (Phase 5) and always fail until then.
`screen_changed` (ADR-0008) passes when the settled state hash differs from `baseline`, the hash the action
was decided on; without a baseline it fails.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from voxos_brain.brain import vision
from voxos_brain.brain.perception import PerceptionFailed, perceive
from voxos_brain.brain.senses import Senses
from voxos_brain.ipc.server import BrainServer
from voxos_brain.schemas.generated.common import Action, ActionType, Condition, ConditionType, ElementQuery
from voxos_brain.schemas.generated.ipc.act_execute import ActExecute
from voxos_brain.schemas.generated.ipc.act_result import ActResult
from voxos_brain.schemas.generated.ipc.perceive_result import PerceiveResult

ELEMENT_TYPES = {
    ConditionType.element_exists,
    ConditionType.element_absent,
    ConditionType.element_value_equals,
    ConditionType.element_value_matches,
    ConditionType.focused_element_is,
}
POLL_S = 0.15
EMPTY_READS_NONE = {"AXTextField", "AXSearchField", "AXTextArea", "AXComboBox"}
CHANGE_S = 1.0  # default budget of a screen_changed check (config timeouts.change_ms, ADR-0022)


@dataclass(frozen=True)
class Check:
    ok: bool
    detail: str = ""
    # The perception the decision used (PRD §4.2 rule 5: every decision carries the state it used).
    state_hash: str | None = None


class Verifier:
    def __init__(
        self,
        server: BrainServer,
        bundle_id: str | None = None,
        *,
        senses: Senses | None = None,
        change_s: float = CHANGE_S,
    ) -> None:
        self.change_s = change_s
        self.server = server
        self.bundle_id = bundle_id
        self.senses = senses or Senses(server)

    async def _perceive(self, query: ElementQuery | None, settle: bool) -> PerceiveResult:
        return await self.senses.perceive(
            bundle_id=self.bundle_id,
            settle=settle,
            locate=[query] if query else None,
            max_candidates=1,
        )

    async def check(self, cond: Condition, *, settle: bool = True, baseline: str | None = None) -> Check:
        t = cond.type
        try:
            if t == ConditionType.screen_changed:
                if baseline is None:
                    return Check(False, "screen_changed needs the pre-action state hash")
                r = await self._perceive(None, settle)
                changed = r.state_hash != baseline
                return Check(changed, "screen changed" if changed else "screen unchanged", r.state_hash)
            if t in ELEMENT_TYPES:
                return await self._element(cond, settle)
            if t in (ConditionType.window_title_contains, ConditionType.url_matches):
                r = await self._perceive(None, settle)
                if t == ConditionType.window_title_contains:
                    title = r.window.title if r.window else ""
                    ok = (cond.value or "").lower() in title.lower()
                    return Check(ok, f"window title {title!r}", r.state_hash)
                url = r.url or ""
                return Check(
                    bool(url and re.search(cond.pattern or cond.value or "", url)),
                    f"url {url!r}",
                    r.state_hash,
                )
            if t == ConditionType.app_frontmost:
                r = await perceive(self.server, settle=settle, max_candidates=1)
                return Check(r.app.bundle_id == cond.bundle_id, f"frontmost {r.app.bundle_id}", r.state_hash)
            if t == ConditionType.app_not_running:
                try:
                    await perceive(self.server, bundle_id=cond.bundle_id, max_candidates=1)
                except PerceptionFailed as e:
                    if e.code == "perceive.app_not_running":
                        return Check(True, f"{cond.bundle_id} is not running")
                    raise
                return Check(False, f"{cond.bundle_id} is still running")
            if t in (ConditionType.file_exists, ConditionType.file_contains):
                return await asyncio.to_thread(_file_check, cond)
            if t == ConditionType.clipboard_equals:
                return await self._clipboard(cond)
            if t in (ConditionType.ocr_text_contains, ConditionType.vlm_judgement):
                return await self._vision(cond)
            return Check(False, f"{t.value} is not supported")
        except PerceptionFailed as e:
            return Check(False, f"perception failed: {e.code}")

    async def _element(self, cond: Condition, settle: bool) -> Check:
        q = cond.query
        if q is None:
            return Check(False, f"{cond.type.value} needs a query")
        if q.candidate_id and not (
            q.fingerprint or q.role or q.title or q.title_contains or q.label_contains
        ):
            return Check(False, "candidate ids change with the state: query by fingerprint, role or title")
        r = await self._perceive(q.model_copy(update={"candidate_id": None}), settle)
        loc = r.located[0] if r.located else None
        count = loc.count if loc else 0
        cand = next((c for c in r.candidates if loc and c.id == loc.candidate_id), None)
        t = cond.type
        if t == ConditionType.element_absent:
            return Check(count == 0, f"{count} match(es)", r.state_hash)
        if cand is None:
            return Check(False, "no matching element", r.state_hash)
        if t == ConditionType.element_exists:
            return Check(True, f"{count} match(es)", r.state_hash)
        if t == ConditionType.focused_element_is:
            return Check(cand.focused, "focused" if cand.focused else "not focused", r.state_hash)
        value = cand.value
        if value is None and cand.role in EMPTY_READS_NONE and not cand.value_redacted:
            # An empty text field reports no value: that is "", not "unreadable" (S19: "Clear the search
            # box" verified the cleared field as a failure). Redacted (secure) values stay unreadable.
            value = ""
        if value is None:
            return Check(False, "element has no readable value", r.state_hash)
        if t == ConditionType.element_value_equals:
            return Check(value == (cond.value or ""), f"value {value!r}", r.state_hash)
        return Check(
            bool(re.search(cond.pattern or cond.value or "", value)), f"value {value!r}", r.state_hash
        )

    async def _vision(self, cond: Condition) -> Check:
        """`ocr_text_contains` (on-device OCR of the app's window) and `vlm_judgement` (cloud VLM, the last
        resort)."""
        tools = self.senses.vision
        if tools is None or not tools.enabled:
            return Check(False, f"{cond.type.value} needs the vision tier (off)")
        if self.bundle_id is None:
            return Check(False, f"{cond.type.value} needs the task's app")
        text = cond.value or ""
        judge = cond.type == ConditionType.vlm_judgement
        if judge and tools.vlm is None:
            return Check(False, "vlm_judgement needs cloud vision ([vision] vlm)")
        try:
            shot = await vision.capture(
                self.server,
                self.bundle_id,
                ocr=not judge,
                languages=vision.languages_for(text),
                include_image=judge,
            )
        except (vision.VisionFailed, TimeoutError) as e:
            return Check(False, f"vision capture failed: {getattr(e, 'code', type(e).__name__)}")
        if not judge:
            ok = vision.ocr_contains(shot, text)
            return Check(ok, f"{'found' if ok else 'not found'} on screen: {text!r}", shot.state_hash)
        assert tools.vlm is not None
        holds, why, _ = await vision.judge(tools.vlm, shot, text)
        return Check(holds, f"vlm: {why}", shot.state_hash)

    async def _clipboard(self, cond: Condition) -> Check:
        req = ActExecute(
            action_id=f"read-{uuid.uuid4().hex[:8]}", action=Action(type=ActionType.read, value="clipboard")
        )
        reply = await self.server.request("act.execute", req, timeout=3)
        if not isinstance(reply.payload, ActResult) or not reply.payload.ok:
            return Check(False, "could not read the clipboard")
        return Check(reply.payload.value == cond.value, "clipboard read")

    async def wait_until(self, cond: Condition, timeout_s: float, *, baseline: str | None = None) -> Check:
        """Poll `check` (settled) until it passes or `timeout_s` runs out. Returns the last check.

        `screen_changed` waits at most `change_s`: the first check is settled (up to the settle budget), so a
        change that hasn't happened by then is not coming; waiting the step timeout only delayed the re-plan
        (S19 baseline: 4 s per unchanged click)."""
        if cond.type == ConditionType.screen_changed:
            timeout_s = min(timeout_s, self.change_s)
        deadline = time.monotonic() + timeout_s
        last = await self.check(cond, settle=True, baseline=baseline)
        while not last.ok and time.monotonic() < deadline:
            await asyncio.sleep(POLL_S)
            last = await self.check(cond, settle=False, baseline=baseline)
        return last


def _file_check(cond: Condition) -> Check:
    path = Path(cond.path or "").expanduser()
    if cond.type == ConditionType.file_exists:
        return Check(path.exists(), str(path))
    try:
        return Check((cond.value or "") in path.read_text(errors="replace"), str(path))
    except OSError as e:
        return Check(False, f"{path}: {e.strerror}")
