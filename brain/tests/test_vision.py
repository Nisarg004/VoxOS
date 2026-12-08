"""Vision tier (T4, ADR-0015): escalation from T2, OCR targeting, VLM fallback, secure labels, tier audit."""

from __future__ import annotations

from typing import Any

from voxos_brain.brain import tiers
from voxos_brain.brain.senses import Senses
from voxos_brain.brain.vision import VisionTools, ocr_find, wanted_texts
from voxos_brain.ipc.server import BrainServer
from voxos_brain.loops.action import ActionLoop, Outcome
from voxos_brain.providers.base import Health, LLMResult, Usage
from voxos_brain.schemas.generated.common import Fingerprint
from voxos_brain.schemas.generated.ipc.vision_result import VisionResult

from .test_action_loop import FakeApp, step
from .test_action_loop import rig as rig  # the fixture

APPROVE = {"x": 140.0, "y": 140.0, "w": 140.0, "h": 56.0}
CLICK_APPROVE = {"type": "click", "target": {"fingerprint": {"title": "Approve"}}}
DECIDED = {"type": "ocr_text_contains", "value": "Decision: Approve"}


def loop(srv: BrainServer, vlm: Any = None, enabled: bool = True) -> ActionLoop:
    senses = Senses(srv, vision=VisionTools(enabled=enabled, vlm=vlm))
    return ActionLoop(srv, bundle_id="com.voxos.bench", preview_ms=1, senses=senses)


async def test_escalates_from_t2_to_ocr_and_clicks_the_box(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.ocr = [("Approve", APPROVE), ("Reject", {"x": 320.0, "y": 140.0, "w": 140.0, "h": 56.0})]
    r = await loop(srv).run_step(step(CLICK_APPROVE, DECIDED))
    assert r.outcome == Outcome.verified and r.method == "vision_click" and r.value_source == "ocr"
    assert [t["tier"] for t in r.tiers] == ["T2", "T4"] and r.tiers[0]["result"] == "target not found"
    assert tiers.audit(r.tiers) == []
    assert app.clicked_text == ["Approve"]
    ex = app.of("act.execute")[-1]["payload"]
    assert ex["tier"] == "T4" and ex["state_hash"].startswith("sha256:v")
    assert ex["action"]["target"]["point"] == {"x": 210.0, "y": 168.0}
    assert ex["action"]["bundle_id"] == "com.voxos.bench"
    # The preview came first and outlined the OCR box.
    prev = app.of("act.preview")[-1]["payload"]
    assert prev["action_id"] == ex["action_id"] and prev["target_frame"] == APPROVE


async def test_no_escalation_when_the_lower_tier_acted(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    act = {"type": "set_value", "target": {"fingerprint": {"identifier": "name"}}, "value": "Asha"}
    post = {"type": "element_value_equals", "query": {"fingerprint": {"identifier": "name"}}, "value": "Zed"}
    r = await loop(srv).run_step(step(act, post, max_retries=0))
    assert r.outcome == Outcome.failed and [t["tier"] for t in r.tiers] == ["T2"]
    assert "could do it twice" in (r.error or "") and app.vision_captures == 0


async def test_ocr_miss_without_vlm_fails_after_two_retries(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    r = await loop(srv).run_step(step(CLICK_APPROVE, DECIDED))
    assert r.outcome == Outcome.failed and "(OCR only)" in (r.error or "")
    assert r.tiers[-1] == {"tier": "T4", "attempts": 3, "result": r.error, "via": None}
    assert app.of("act.execute") == [], "never act without a located target"


async def test_ambiguous_ocr_is_not_clicked(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.ocr = [("Approve", APPROVE), ("Approve", {"x": 500.0, "y": 140.0, "w": 140.0, "h": 56.0})]
    r = await loop(srv).run_step(step(CLICK_APPROVE, DECIDED))
    assert r.outcome == Outcome.failed and "2 matches" in (r.error or "")
    assert app.of("act.execute") == []


class FakeVLM:
    name = "fake-vlm"
    location = "cloud"

    def __init__(self, x: int, y: int, confidence: float = 0.9) -> None:
        self.x, self.y, self.confidence = x, y, confidence
        self.calls = 0

    async def complete_json(self, system: str, user: str, output: Any, **kw: Any) -> Any:
        self.calls += 1
        assert kw.get("images"), "the screenshot goes with the question"
        v = output(found=True, x=self.x, y=self.y, what="star icon", confidence=self.confidence)
        return LLMResult(value=v, usage=Usage(cost_usd=0.004), model="fake", attempts=1)

    async def health(self) -> Health:
        return Health(self.name, "cloud", True, "")

    async def aclose(self) -> None:
        pass


async def test_vlm_grounds_an_icon_ocr_cannot_read(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    star = {"x": 140.0, "y": 240.0, "w": 56.0, "h": 56.0}
    app.ocr = [("", star)]  # an icon: no text
    vlm = FakeVLM(x=136, y=296)  # image pixels; 0.5 pt per px from the window origin (100, 100)
    act = {"type": "click", "target": {"fingerprint": {"label": "star (favourite) icon"}}}
    r = await loop(srv, vlm).run_step(step(act, {"type": "ocr_text_contains", "value": "Decision"}))
    assert r.outcome == Outcome.verified and r.value_source == "vlm" and vlm.calls == 1
    assert app.of("act.execute")[-1]["payload"]["action"]["target"]["point"] == {"x": 168.0, "y": 248.0}
    assert r.cost_usd == 0.004


async def test_low_confidence_vlm_point_is_not_used(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    act = {"type": "click", "target": {"fingerprint": {"label": "star icon"}}}
    r = await loop(srv, FakeVLM(10, 10, confidence=0.3)).run_step(step(act, DECIDED))
    assert r.outcome == Outcome.failed and app.of("act.execute") == []


async def test_password_named_field_is_handed_off(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    app.ocr = [("Password", APPROVE)]
    act = {"type": "set_value", "target": {"fingerprint": {"title": "Password"}}, "value": "x"}
    r = await loop(srv).run_step(step(act, DECIDED))
    assert r.outcome == Outcome.handoff and app.of("act.execute") == []


async def test_vision_off_means_no_capture(rig: tuple[BrainServer, FakeApp]) -> None:
    srv, app = rig
    r = await loop(srv, enabled=False).run_step(step(CLICK_APPROVE, DECIDED))
    assert r.outcome == Outcome.failed and app.vision_captures == 0
    assert "vision tier is off" in (r.error or "")


def test_ocr_find_exact_then_whole_word() -> None:
    res = VisionResult.model_validate(
        {
            "bundle_id": "b",
            "window_frame": {"x": 0, "y": 0, "w": 10, "h": 10},
            "state_hash": "s",
            "timestamp": 1,
            "ocr": [
                {"text": "Approve all", "frame": {"x": 0, "y": 0, "w": 1, "h": 1}, "confidence": 1},
                {"text": "approve", "frame": {"x": 5, "y": 0, "w": 1, "h": 1}, "confidence": 1},
                {"text": "Disapproved", "frame": {"x": 9, "y": 0, "w": 1, "h": 1}, "confidence": 1},
            ],
        }
    )
    m = ocr_find(res, ["Approve"])
    assert m is not None and m.exact and m.text.frame.x == 5 and m.count == 1
    m = ocr_find(res, ["all"])
    assert m is not None and not m.exact and m.text.text == "Approve all"
    assert ocr_find(res, ["prove"]) is None
    assert wanted_texts(Fingerprint(title="A", label="B")) == ["A", "B"]


def test_tier_audit() -> None:
    ok = [{"tier": "T2", "attempts": 1, "result": "target not found"}, {"tier": "T4", "attempts": 2}]
    assert tiers.audit(ok) == []
    assert tiers.audit([{"tier": "T3", "attempts": 3, "result": "x"}, {"tier": "T4", "attempts": 1}]) == []
    assert tiers.audit([{"tier": "T4", "attempts": 1}]) != []
    assert tiers.audit([{"tier": "T2", "attempts": 1, "result": "x"}, {"tier": "T3", "attempts": 1}]) != []
    assert (
        tiers.audit([{"tier": "T2", "attempts": 1, "result": "verified"}, {"tier": "T4", "attempts": 1}])
        != []
    )
    assert tiers.audit([{"tier": "T0", "attempts": 1, "result": "x"}, {"tier": "T4", "attempts": 1}]) != []


async def test_tier_preference_looks_once_but_never_skips(rig: tuple[BrainServer, FakeApp]) -> None:
    """After 3 steps where the app's AX found nothing and vision did, T2 is still tried, but quickly."""
    import time

    from voxos_brain.memory.tiers import TierMemory

    srv, app = rig
    app.ocr = [("Approve", APPROVE)]
    lp = loop(srv)
    lp.senses.tier_memory = TierMemory()
    slow = step(CLICK_APPROVE, DECIDED, timeout_ms=1500)
    for _ in range(3):
        r = await lp.run_step(slow)
        assert r.outcome == Outcome.verified and not r.quick_base
    t0 = time.perf_counter()
    r = await lp.run_step(slow)
    assert r.outcome == Outcome.verified and r.quick_base
    assert [t["tier"] for t in r.tiers] == ["T2", "T4"] and r.tiers[0].get("quick") is True
    assert tiers.audit(r.tiers) == []
    assert r.latency_ms.get("perceive", 0) < 1000, "one look, not the 1.5 s wait"
    assert time.perf_counter() - t0 < 3
    # Another app learned nothing.
    assert not lp.senses.tier_memory.quick_base("com.other")
