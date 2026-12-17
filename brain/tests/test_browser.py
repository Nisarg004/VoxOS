"""Browser tier (T3, ADR-0014): DOM perception, locate/prune/hashes, actions and the secure-field guard.

Pure tests always run. The headless tests launch Playwright's own Chromium (Chrome for Testing) through the
same profile launcher and CDP path as the VoxOS Chrome; skipped when that
browser is not installed (CI).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from voxos_brain.brain.senses import Senses
from voxos_brain.browser import profile
from voxos_brain.browser.dom import (
    DomNode,
    candidate_id,
    element_hash,
    locate,
    prune,
    similarity,
    state_hash,
)
from voxos_brain.browser.session import BrowserSession, key_combo
from voxos_brain.config import Browser
from voxos_brain.schemas.generated.common import (
    Action,
    ActionTarget,
    ActionType,
    DomFingerprint,
    ElementQuery,
    Fingerprint,
    Rect,
    Tier,
)
from voxos_brain.schemas.generated.ipc.act_execute import ActExecute
from voxos_brain.schemas.generated.ipc.act_result import ActErrorCode, ActResult


def node(path: str, role: str = "AXButton", **kw: Any) -> DomNode:
    base: dict[str, Any] = {
        "enabled": True,
        "focused": False,
        "frame": Rect(x=0, y=0, w=10, h=10),
        "visible": True,
        "actionable": role.startswith("AX")
        and role not in ("AXStaticText", "AXHeading", "AXCell", "AXGroup"),
    }
    base.update(kw)
    return DomNode(path=path, role=role, **base)


# ---------------------------------------------------------------- pure


def test_candidate_ids_are_stable_and_marked_dom() -> None:
    assert candidate_id("body > main > button") == candidate_id("body > main > button")
    assert candidate_id("a").startswith("d") and len(candidate_id("a")) == 7
    assert candidate_id("a") != candidate_id("b")


def test_locate_by_identifier_role_title_and_css() -> None:
    nodes = [
        node("p1", title="Save"),
        node("p2", title="Save", identifier="save_btn"),
        node("p3", role="AXTextField", label="Name", identifier="name"),
    ]
    assert locate(ElementQuery(fingerprint=Fingerprint(identifier="save_btn")), nodes) == (1, 1)
    best, count = locate(ElementQuery(fingerprint=Fingerprint(role="AXButton", title="Save")), nodes)
    assert count == 2 and best in (0, 1)
    # A DOM selector breaks the tie (AX/DOM fingerprint unification: same Fingerprint, both tiers).
    fp = Fingerprint(role="AXButton", title="Save", dom=DomFingerprint(css="p1"))
    assert locate(ElementQuery(fingerprint=fp), nodes)[0] == 0
    assert locate(ElementQuery(fingerprint=Fingerprint(identifier="nope")), nodes) == (None, 0)
    assert locate(ElementQuery(title_contains="sav"), nodes)[1] == 2
    assert locate(ElementQuery(label_contains="nam"), nodes)[0] == 2


def test_locate_prefers_visible() -> None:
    nodes = [node("p1", title="Next", visible=False), node("p2", title="Next")]
    assert locate(ElementQuery(title="Next"), nodes) == (1, 2)


def test_prune_ranks_by_goal_and_keeps_pins_and_focus() -> None:
    nodes = [node(f"p{i}", title=f"Item {i}") for i in range(30)]
    nodes.append(node("search", role="AXTextField", label="Search clients"))
    nodes.append(node("hidden", title="Search", visible=False))
    nodes.append(node("disabled", title="Search now", enabled=False))
    nodes[3] = node("p3", title="Item 3", focused=True)
    kept, eligible = prune(nodes, "type in the search clients field", None, max_candidates=5, pinned=[7])
    assert eligible == 31  # hidden and disabled are not candidates
    assert kept[0] == 7 and kept[1] == 30
    assert 3 in kept, "the focused element is always reported"
    assert len(kept) == 5


def test_text_bearing_only_when_asked() -> None:
    nodes = [node("t", role="AXStaticText", title="Total 1,200", actionable=False)]
    assert prune(nodes, None, None)[0] == []
    assert prune(nodes, None, None, include_text_bearing=True)[0] == [0]


def test_state_hash_and_element_hash() -> None:
    a = [node("p1", title="Save", frame=Rect(x=0, y=0, w=10, h=10))]
    moved = [node("p1", title="Save", frame=Rect(x=0, y=50, w=10, h=10))]
    renamed = [node("p1", title="Save draft")]
    assert state_hash("u", "t", a) != state_hash("u", "t", moved)
    assert state_hash("u", "t", a) != state_hash("u2", "t", a)
    # Scrolling a target into view is not a change; a new label is.
    assert element_hash(a[0]) == element_hash(moved[0])
    assert element_hash(a[0]) != element_hash(renamed[0])


def test_secure_values_never_reach_candidates_or_hashes() -> None:
    from voxos_brain.browser.dom import to_candidate

    pw = node("pw", role="AXSecureTextField", value=None, value_redacted=True)
    c = to_candidate(pw)
    assert c.value is None and c.value_redacted is True and c.source.value == "dom"
    assert "hunter2" not in state_hash("u", "t", [pw])


def test_similarity() -> None:
    assert similarity(["search", "clients"], "Search clients") > 0.9
    assert similarity(["search"], "Next page") == 0


def test_key_combo_names() -> None:
    assert key_combo(["cmd", "a"]) == "Meta+a"
    assert key_combo(["return"]) == "Enter"
    assert key_combo(["shift", "tab"]) == "Shift+Tab"
    assert key_combo(["f5"]) == "F5"
    with pytest.raises(ValueError):
        key_combo(["hyper"])


class _FakeBrowser:
    bundle_id = "com.google.Chrome"
    connected = True

    class endpoint:
        pid = 4242


def test_senses_routes_by_app_and_pid() -> None:
    s = Senses(server=None, browser=_FakeBrowser())  # type: ignore[arg-type]
    assert s.dom("com.google.Chrome") and s.tier("com.google.Chrome") == Tier.T3
    assert not s.dom("com.voxos.bench") and s.tier("com.voxos.bench") is None
    assert s.is_browser_pid(4242) and not s.is_browser_pid(1)
    s.dom_allowed = False  # the user's own Chrome window was frontmost
    assert not s.dom("com.google.Chrome")
    assert not Senses(server=None).dom("com.google.Chrome")  # type: ignore[arg-type]


def test_senses_keeps_app_only_actions_in_the_app() -> None:
    s = Senses(server=None, browser=_FakeBrowser())  # type: ignore[arg-type]

    def req(**a: Any) -> ActExecute:
        return ActExecute(action_id="a", action=Action(**a))

    chrome = "com.google.Chrome"
    assert s._dom_action(req(type=ActionType.click, target=ActionTarget(candidate_id="d1")), chrome)
    assert s._dom_action(req(type=ActionType.open, url="https://example.test"), chrome)
    assert not s._dom_action(req(type=ActionType.open, bundle_id=chrome), chrome)
    assert not s._dom_action(req(type=ActionType.applescript, script="x"), chrome)
    assert not s._dom_action(req(type=ActionType.read, value="clipboard"), chrome)
    assert not s._dom_action(req(type=ActionType.click, target=ActionTarget(candidate_id="c1")), "com.x")


# ---------------------------------------------------------------- headless Chromium

PAGE = """<!doctype html><html><head><title>T3 test</title><style>
  #modal { position: fixed; inset: 0; background: rgba(0,0,0,.3); }
  .far { margin-top: 2000px; }
</style></head><body>
<main>
  <h1>Update details</h1>
  <section aria-label="Contact">
    <label for="name">Name</label><input id="name" data-testid="f_name" placeholder="Full name">
    <label for="pw">Password</label><input id="pw" type="password" value="hunter2">
    <label><input type="checkbox" data-testid="agree"> I agree</label>
    <label for="st">State</label><select id="st" data-testid="f_state">
      <option value="">Select a state</option><option value="MH">Maharashtra</option>
      <option>Goa</option></select>
    <div data-testid="period" role="group" aria-label="Period">
      <button type="button" onclick="this.parentElement.dataset.value='2026-08'">2026-08</button>
      <button type="button" onclick="this.parentElement.dataset.value='2026-09'">2026-09</button>
    </div>
    <span data-testid="save_wrap"><button type="button" onclick="document.title='saved'">Save</button></span>
    <button type="button" disabled>Delete</button>
    <button type="button" style="display:none">Hidden</button>
    <p class="far"><button type="button" id="far" onclick="document.title='far'">Far away</button></p>
  </section>
</main>
</body></html>"""


def _chromium() -> str | None:
    root = Path.home() / "Library" / "Caches" / "ms-playwright"
    for exe in sorted(root.glob("chromium-*/chrome-mac*/*.app/Contents/MacOS/*"), reverse=True):
        if exe.is_file():
            return str(exe)
    return None


CHROMIUM = _chromium()
needs_chromium = pytest.mark.skipif(CHROMIUM is None, reason="Playwright's Chromium is not installed")


@pytest.fixture
async def session(tmp_path: Path) -> AsyncIterator[BrowserSession]:
    assert CHROMIUM is not None
    cfg = Browser(chrome_path=CHROMIUM, bundle_id="org.chromium.test")
    prof = tmp_path / "profile"
    prof.mkdir()
    # The test Chromium never touches the login keychain: without these flags macOS asks for "Chromium Safe
    # Storage" on every launch (the user saw a prompt per test).
    test_flags = ("--headless=new", "--use-mock-keychain", "--password-store=basic")
    ep = await asyncio.to_thread(profile.launch, cfg, prof, "about:blank", test_flags)
    s = BrowserSession(ep, bundle_id=cfg.bundle_id)
    await s.connect()
    page = tmp_path / "page.html"
    page.write_text(PAGE)
    await s.goto(page.as_uri())
    try:
        yield s
    finally:
        await s.close()
        await asyncio.to_thread(profile.quit_browser, prof)


async def _perceive(s: BrowserSession, *queries: Fingerprint, **kw: Any) -> Any:
    return await s.perceive(locate_queries=[ElementQuery(fingerprint=q) for q in queries] or None, **kw)


def _execute(r: Any, cid: str, type_: ActionType, **a: Any) -> ActExecute:
    return ActExecute(
        action_id="a1",
        action=Action(type=type_, target=ActionTarget(candidate_id=cid), **a),
        state_hash=r.state_hash,
        tier=Tier.T3,
    )


@needs_chromium
async def test_dom_perception(session: BrowserSession) -> None:
    r = await _perceive(session, max_candidates=60, include_text_bearing=True)
    by_role: dict[str, list[Any]] = {}
    for c in r.candidates:
        by_role.setdefault(c.role, []).append(c)
    assert all(c.source.value == "dom" and c.id.startswith("d") for c in r.candidates)
    assert r.url.startswith("file://") and r.window.title == "T3 test"
    name = next(c for c in r.candidates if c.identifier == "f_name")
    assert name.role == "AXTextField" and name.label == "Name" and name.placeholder == "Full name"
    assert "Contact" in (name.nearby_text or [])
    pw = next(c for c in r.candidates if c.role == "AXSecureTextField")
    assert pw.value is None and pw.value_redacted, "a password value never leaves the page"
    assert r.secure_fields_present
    assert "hunter2" not in json.dumps(r.model_dump(mode="json"))
    sel = next(c for c in r.candidates if c.identifier == "f_state")
    assert sel.role == "AXPopUpButton" and sel.value == "Select a state"
    save = next(c for c in r.candidates if c.title == "Save")
    assert save.identifier == "save_wrap", "a test id on a one-control wrapper names the control"
    titles = {c.title for c in r.candidates}
    assert "Hidden" not in titles and "Delete" not in titles  # hidden, disabled
    # Below the fold: still a candidate (a DOM action scrolls to it), ranked after every on-screen control.
    order = [c.title for c in r.candidates if c.role in ("AXButton", "AXTextField", "AXCheckBox")]
    assert order[-1] == "Far away"
    assert "Update details" in titles  # heading (text-bearing)
    # Frames are global screen points, inside the viewport.
    assert name.frame.w > 0 and name.frame.y >= r.window.frame.y
    # The same state twice gives the same hash and ids.
    r2 = await _perceive(session, max_candidates=60, include_text_bearing=True)
    assert r2.state_hash == r.state_hash and [c.id for c in r2.candidates] == [c.id for c in r.candidates]


@needs_chromium
async def test_locate_finds_offscreen_rendered_elements(session: BrowserSession) -> None:
    r = await _perceive(session, Fingerprint(identifier="far"), Fingerprint(identifier="nope"))
    assert r.located[0].count == 1 and r.located[0].candidate_id is not None
    assert r.located[1].count == 0 and r.located[1].candidate_id is None
    # Pinned even though it is off screen: the action scrolls it into view.
    assert r.candidates[0].id == r.located[0].candidate_id
    assert r.candidates[0].frame.y > r.window.frame.y + r.window.frame.h, (
        "reported where it is: below the fold"
    )
    # About to act on it: reveal scrolls it into view first, so the preview outlines what the user sees.
    shown = await session.perceive(
        locate_queries=[ElementQuery(fingerprint=Fingerprint(identifier="far"))], reveal=True
    )
    far = shown.candidates[0]
    assert shown.window is not None and shown.window.frame is not None
    vp = shown.window.frame
    assert vp.y <= far.frame.y <= vp.y + vp.h
    assert shown.state_hash != r.state_hash
    res = await session.perform(_execute(shown, far.id, ActionType.click), timeout_s=3)
    assert res.ok and res.method == "dom_click"
    assert await (await session.page()).title() == "far"


@needs_chromium
async def test_dom_actions(session: BrowserSession) -> None:
    page = await session.page()
    fp_name = Fingerprint(identifier="f_name")
    r = await _perceive(session, fp_name)
    res = await session.perform(
        _execute(r, r.located[0].candidate_id, ActionType.set_value, value="आशा ट्रेडर्स"), timeout_s=3
    )
    assert res.ok and res.method == "dom_fill"
    assert await page.input_value("#name") == "आशा ट्रेडर्स", "Devanagari goes in without key events"

    r = await _perceive(session, Fingerprint(identifier="f_state"))
    res = await session.perform(
        _execute(r, r.located[0].candidate_id, ActionType.select_option, value="Maharashtra"), timeout_s=3
    )
    assert res.ok and await page.input_value("#st") == "MH"

    r = await _perceive(session, Fingerprint(identifier="agree"))
    res = await session.perform(
        _execute(r, r.located[0].candidate_id, ActionType.set_value, value="true"), timeout_s=3
    )
    assert res.ok and await page.is_checked("[data-testid=agree]")

    r = await _perceive(session, Fingerprint(identifier="period"))
    res = await session.perform(
        _execute(r, r.located[0].candidate_id, ActionType.select_option, value="2026-08"), timeout_s=3
    )
    assert res.ok and res.method == "dom_click_option"
    assert await page.get_attribute("[data-testid=period]", "data-value") == "2026-08"

    r = await _perceive(session, Fingerprint(identifier="save_wrap"))
    res = await session.perform(_execute(r, r.located[0].candidate_id, ActionType.click), timeout_s=3)
    assert res.ok and await page.title() == "saved"

    r = await _perceive(session, fp_name)
    res = await session.perform(_execute(r, r.located[0].candidate_id, ActionType.read), timeout_s=3)
    assert res.ok and res.value == "आशा ट्रेडर्स"


@needs_chromium
async def test_secure_field_guard(session: BrowserSession) -> None:
    page = await session.page()
    r = await _perceive(session, Fingerprint(role="AXSecureTextField"))
    cid = r.located[0].candidate_id
    cases: list[tuple[ActionType, dict[str, Any]]] = [
        (ActionType.set_value, {"value": "x"}),
        (ActionType.type_text, {"value": "x"}),
        (ActionType.key_combo, {"keys": ["cmd", "v"]}),
    ]
    for t, extra in cases:
        res = await session.perform(_execute(r, cid, t, **extra), timeout_s=3)
        assert res.error is not None and res.error.code == ActErrorCode.handoff_required_secure_field, t
    # Untargeted keys while a password field has focus.
    await page.focus("#pw")
    res = await session.perform(
        ActExecute(action_id="a2", action=Action(type=ActionType.type_text, value="x"), tier=Tier.T3),
        timeout_s=3,
    )
    assert res.error is not None and res.error.code == ActErrorCode.handoff_required_secure_field
    # Reading it never returns the value.
    res = await session.perform(_execute(r, cid, ActionType.read), timeout_s=3)
    assert res.ok and res.value is None
    assert await page.input_value("#pw") == "hunter2"


@needs_chromium
async def test_stale_target_is_refused(session: BrowserSession) -> None:
    page = await session.page()
    r = await _perceive(session, Fingerprint(identifier="save_wrap"))
    cid = r.located[0].candidate_id
    await page.evaluate("document.querySelector('[data-testid=save_wrap] button').textContent = 'Delete all'")
    res = await session.perform(_execute(r, cid, ActionType.click), timeout_s=3)
    assert res.error is not None and res.error.code == ActErrorCode.stale_state
    assert await page.title() == "T3 test", "nothing was clicked"
    res = await session.perform(
        ActExecute(
            action_id="a3",
            action=Action(type=ActionType.click, target=ActionTarget(candidate_id=cid)),
            state_hash="sha256:unknown",
            tier=Tier.T3,
        ),
        timeout_s=3,
    )
    assert res.error is not None and res.error.code == ActErrorCode.stale_state


@needs_chromium
async def test_stop_cancels_an_action_in_flight(session: BrowserSession) -> None:
    page = await session.page()
    # A button that is covered (not clickable): Playwright waits for it; the stop must win.
    await page.evaluate("const m = document.createElement('div'); m.id = 'modal'; document.body.append(m);")
    r = await _perceive(session, Fingerprint(identifier="save_wrap"))
    cancel = asyncio.Event()
    asyncio.get_running_loop().call_later(0.2, cancel.set)
    res: ActResult = await session.perform(
        _execute(r, r.located[0].candidate_id, ActionType.click), timeout_s=5, cancel=cancel
    )
    assert res.error is not None and res.error.code == ActErrorCode.cancelled
    assert (res.duration_ms or 0) < 1500
    assert await page.title() == "T3 test"


@needs_chromium
async def test_settle_reports_quiet(session: BrowserSession) -> None:
    r = await session.perceive(settle=True)
    assert r.settle is not None and r.settle.outcome.value == "quiet"


@needs_chromium
async def test_reconnects_when_the_last_tab_was_closed(session: BrowserSession) -> None:
    """S11 run: with every tab closed, Chrome keeps running but CDP had no context to attach to."""
    for p in list((await session.page()).context.pages):
        await p.close()
    await session.close()
    again = BrowserSession(session.endpoint, bundle_id=session.bundle_id)
    await again.connect()
    try:
        r = await again.perceive()
        assert r.app.bundle_id == session.bundle_id
    finally:
        await again.close()


@needs_chromium
async def test_row_buttons_know_their_row(session: BrowserSession) -> None:
    """Variant C of bench-web: a div grid, every row's button just says "Open". The row's leading text tells
    them apart (S11 agent run: the planner had to search to find the right row)."""
    page = await session.page()
    await page.evaluate(
        """() => {
      const g = document.createElement('div');
      const rows = [['₹ 1,200', 'Amberleaf Paper'], ['₹ 3,400', 'Banerjee Spices'], ['₹ 990', 'Bluepeak']];
      for (const [amt, name] of rows) {
        const r = document.createElement('div'); r.className = 'gr';
        r.innerHTML = `<div>${amt}</div><div>${name}</div><div>2026-09</div>`
          + `<div><button type=button>Open</button></div>`;
        g.append(r);
      }
      document.querySelector('main').prepend(g);
    }"""
    )
    r = await session.perceive(max_candidates=60)
    opens = [c for c in r.candidates if c.title == "Open"]
    assert len(opens) == 3
    assert [(c.nearby_text or [""])[0] for c in opens] == ["Amberleaf Paper", "Banerjee Spices", "Bluepeak"]


@needs_chromium
async def test_single_element_reread_agrees_with_full_perception(session: BrowserSession) -> None:
    """S11 agent run: a button inside a test-id group of several controls (bench-web variant C's period
    segment) inherited the group's id when re-read alone, so every action on it was refused as stale."""
    r = await _perceive(session, max_candidates=60)
    snap = session._snapshots[r.state_hash]
    page = await session.page()
    for c in r.candidates:
        node = snap.by_id[c.id]
        raw = await session._collect(page, node.path)
        again = DomNode.from_js(raw["nodes"][0])
        assert element_hash(again) == element_hash(node), c.title
    period = [c for c in r.candidates if c.title in ("2026-08", "2026-09")]
    assert period and all(c.identifier is None for c in period)


def test_a_hung_voxos_chrome_on_the_profile_is_stopped_before_relaunch(tmp_path: Path) -> None:
    """S21: a VoxOS Chrome that stopped answering made every new launch hand off to it and exit."""
    import subprocess
    import sys

    from voxos_brain.browser import profile as prof

    fake = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={tmp_path}"]
    )
    other = subprocess.Popen(  # a process on another profile must survive
        [sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={tmp_path}-other"]
    )
    try:
        assert fake.pid in prof._profile_pids(tmp_path)
        prof._stop_stale(tmp_path, wait_s=5)
        assert fake.wait(timeout=5) is not None
        assert other.poll() is None
    finally:
        for p in (fake, other):
            p.kill()
            p.wait()
