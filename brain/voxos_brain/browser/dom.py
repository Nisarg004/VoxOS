"""DOM perception, the pure part (T3, ADR-0014): from the collector's flat node list (collect.js) to a
`perceive.result` with `source: dom` candidates. Mirrors the app's AX pipeline (VoxEyes `Locator`, `Pruner`,
`StateHash`) so the planner, the gates and the verifier see the same shapes from both tiers.

Differences from the AX side, on purpose:
- An element counts as present when it is rendered (laid out, not hidden), even if it is scrolled out of the
  viewport: a DOM action scrolls it into view first. Enabled controls scrolled out of view are candidates too,
  ranked below on-screen ones; controls covered by something else (a modal) are not.
- Spatial hints use absolute positions only ("top right"); relative hints ("below Period") are AX-only
  for now.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from voxos_brain.schemas.generated.common import ElementQuery, Fingerprint, Rect
from voxos_brain.schemas.generated.ipc.perceive_result import (
    AppInfo,
    Candidate,
    CandidateSource,
    LocateResult,
    PerceiveResult,
    PerceiveStats,
    WindowInfo,
)

MAX_CANDIDATES = 15
PLANNING_MAX_CANDIDATES = 60
TEXT_BEARING = {"AXStaticText", "AXHeading", "AXCell"}
STOPWORDS = {
    "the", "a", "an", "to", "on", "in", "of", "and", "or", "for", "with", "into", "at", "my", "this", "that",
    "it", "is", "please", "then", "from", "by", "as", "its",
}  # fmt: skip
WEAK = {
    "click", "press", "tap", "hit", "open", "select", "choose", "pick", "enter", "type", "set", "fill",
    "write",
    "button", "field", "box", "menu", "item", "link", "tab", "checkbox", "toggle", "switch", "row", "option",
    "go", "show", "find",
}  # fmt: skip


@dataclass
class DomNode:
    path: str
    role: str
    enabled: bool
    focused: bool
    frame: Rect
    visible: bool
    actionable: bool
    subrole: str | None = None
    # Scrolled out of the viewport (not covered): a DOM action can scroll it into view first.
    offscreen: bool = False
    identifier: str | None = None
    title: str | None = None
    label: str | None = None
    value: str | None = None
    value_redacted: bool = False
    placeholder: str | None = None
    text_input: bool = False
    tag: str = ""
    nearby_text: list[str] = field(default_factory=list)

    @classmethod
    def from_js(cls, d: dict[str, Any]) -> DomNode:
        f = d["frame"]
        return cls(
            path=d["path"],
            role=d["role"],
            subrole=d.get("subrole"),
            identifier=d.get("identifier"),
            title=d.get("title"),
            label=d.get("label"),
            value=d.get("value"),
            value_redacted=bool(d.get("value_redacted")),
            placeholder=d.get("placeholder"),
            enabled=bool(d.get("enabled", True)),
            focused=bool(d.get("focused")),
            frame=Rect(x=f["x"], y=f["y"], w=f["w"], h=f["h"]),
            visible=bool(d.get("visible")),
            offscreen=bool(d.get("offscreen")),
            actionable=bool(d.get("actionable")),
            text_input=bool(d.get("text_input")),
            tag=d.get("tag", ""),
            nearby_text=list(d.get("nearby_text") or []),
        )

    @property
    def secure(self) -> bool:
        return self.role == "AXSecureTextField"

    def texts(self) -> list[str]:
        """Title and label; for text-bearing elements the value too (VoxEyes `Locator.visibleTexts`)."""
        out = [t for t in (self.title, self.label) if t]
        if self.role in TEXT_BEARING and self.value:
            out.append(self.value)
        return out


def candidate_id(path: str) -> str:
    """`d` + 6 hex of the path's SHA-256: stable for the same element in the same page, whatever the goal."""
    return "d" + hashlib.sha256(path.encode()).hexdigest()[:6]


# ------------------------------------------------------------------ locate (VoxEyes Locator)


def _fingerprint_score(fp: Fingerprint, n: DomNode) -> float | None:
    score = 0.0
    if fp.identifier is not None:
        if fp.identifier != n.identifier:
            return None
        score += 10
    if fp.role is not None:
        if fp.role != n.role:
            return None
        score += 1
    if fp.subrole is not None and fp.subrole != n.subrole:
        score -= 0.5
    texts = n.texts()
    if fp.identifier is None:
        if fp.title is not None and fp.title not in texts:
            return None
        if fp.label is not None and fp.label not in texts:
            return None
    if fp.title is not None or fp.label is not None:
        score += 1
    if fp.path is not None and fp.path == n.path:
        score += 2
    if fp.dom is not None and fp.dom.css is not None and fp.dom.css == n.path:
        score += 2
    for t in fp.near_text or []:
        if t in n.nearby_text:
            score += 0.5
    return score if score > 0 else None


def match_score(q: ElementQuery, n: DomNode) -> float | None:
    """A match score (higher is better), or None. All given criteria must hold."""
    texts = [t.lower() for t in n.texts()]
    score = 1.0
    if q.role is not None and q.role != n.role:
        return None
    if q.subrole is not None and q.subrole != n.subrole:
        return None
    if q.title is not None and q.title.lower() not in texts:
        return None
    if q.title_contains is not None and not any(q.title_contains.lower() in t for t in texts):
        return None
    if q.label_contains is not None and q.label_contains.lower() not in (n.label or "").lower():
        return None
    if q.fingerprint is not None:
        s = _fingerprint_score(q.fingerprint, n)
        if s is None:
            return None
        score += s
    # Prefer what the user can see.
    if n.visible:
        score += 0.25
    return score


def locate(q: ElementQuery, nodes: list[DomNode]) -> tuple[int | None, int]:
    """Index of the best match and the number of matches (rendered elements only)."""
    best: tuple[int, float] | None = None
    count = 0
    for i, n in enumerate(nodes):
        s = match_score(q, n)
        if s is None:
            continue
        count += 1
        if best is None or s > best[1]:
            best = (i, s)
    return (best[0] if best else None), count


# ------------------------------------------------------------- prune (VoxEyes Pruner, lexical + absolute)


def tokenize(text: str) -> list[str]:
    return [w for w in re.split(r"[^\w]+", text.lower()) if w and w != "_"]


def _weight(term: str) -> float:
    if term in STOPWORDS:
        return 0.0
    return 0.25 if term in WEAK else 1.0


def _matches(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 4 and long.startswith(short)


def similarity(query: list[str], text: str) -> float:
    terms = [t for t in tokenize(text) if _weight(t) > 0]
    total = sum(_weight(t) for t in query)
    if not terms or total <= 0:
        return 0.0
    matched = sum(_weight(q) for q in query if any(_matches(t, q) for t in terms))
    recall = matched / total
    if recall <= 0:
        return 0.0
    precision = sum(1 for t in terms if any(_matches(q, t) for q in query)) / len(terms)
    return 0.7 * recall + 0.3 * precision


def _positions(goal: str) -> tuple[list[str], set[str]]:
    terms, pos = [], set()
    for w in tokenize(goal):
        if w in ("top", "upper"):
            pos.add("top")
        elif w in ("bottom", "lower"):
            pos.add("bottom")
        elif w in ("left", "leftmost"):
            pos.add("left")
        elif w in ("right", "rightmost"):
            pos.add("right")
        elif w != "corner":
            terms.append(w)
    return terms, pos


def lexical_score(query: list[str], n: DomNode) -> float:
    if not query:
        return 0.0
    own = [t for t in (n.title, n.label, n.value, n.placeholder) if t]
    best = max((similarity(query, t) for t in own), default=0.0)
    for t in n.nearby_text:
        best = max(best, 0.6 * similarity(query, t))
    if n.identifier:
        best = max(best, 0.3 * similarity(query, n.identifier.replace("_", " ").replace("-", " ")))
    return best


# Off-screen controls rank below on-screen ones (a DOM action scrolls them into view first; ADR-0014).
OFFSCREEN_PENALTY = 0.5


def eligible(n: DomNode, include_text_bearing: bool) -> bool:
    if n.actionable and n.enabled and n.offscreen:
        return True
    if not n.visible:
        return False
    if n.actionable:
        return n.enabled
    return include_text_bearing and n.role in TEXT_BEARING and bool(n.title or n.value)


def prune(
    nodes: list[DomNode],
    goal: str | None,
    viewport: Rect | None,
    *,
    include_text_bearing: bool = False,
    max_candidates: int = MAX_CANDIDATES,
    pinned: list[int] | None = None,
) -> tuple[list[int], int]:
    """Indices kept (best first; pinned first) and the eligible count."""
    max_candidates = max(1, min(max_candidates, PLANNING_MAX_CANDIDATES))
    terms, positions = _positions(goal or "")
    scored: list[tuple[float, int]] = []
    for i, n in enumerate(nodes):
        if not eligible(n, include_text_bearing):
            continue
        s = lexical_score(terms, n)
        if not n.visible:
            s -= OFFSCREEN_PENALTY
        if positions and viewport is not None and viewport.w > 0 and viewport.h > 0:
            cx = min(max((n.frame.x + n.frame.w / 2 - viewport.x) / viewport.w, 0), 1)
            cy = min(max((n.frame.y + n.frame.h / 2 - viewport.y) / viewport.h, 0), 1)
            bonus = {"top": 1 - cy, "bottom": cy, "left": 1 - cx, "right": cx}
            s += 0.25 * sum(bonus[p] for p in positions) / len(positions)
        if n.focused:
            s += 0.01
        scored.append((s, i))
    count = len(scored)
    scored.sort(key=lambda t: (-t[0], t[1]))
    pins: list[int] = []
    for i in pinned or []:
        if i not in pins:
            pins.append(i)
    pins = pins[:max_candidates]
    rest = [i for _, i in scored if i not in pins]
    kept = pins + rest[: max_candidates - len(pins)]
    if not any(nodes[i].focused for i in kept) and len(kept) > len(pins):
        focused = next((i for i in rest[max_candidates - len(pins) :] if nodes[i].focused), None)
        if focused is not None:
            kept[-1] = focused
    return kept, count


# ------------------------------------------------------------------ hashes (VoxEyes StateHash)


def _line(n: DomNode, *, with_focus: bool = True, with_frame: bool = True) -> str:
    value = ("<secure:set>" if n.value_redacted else "<secure>") if n.secure else (n.value or "")
    f = n.frame
    fields = [
        n.path,
        n.role,
        n.subrole or "",
        n.identifier or "",
        n.title or "",
        n.label or "",
        value,
        "1" if n.enabled else "0",
        "F" if (with_focus and n.focused) else "",
        f"{round(f.x)},{round(f.y)},{round(f.w)},{round(f.h)}" if with_frame else "",
    ]
    return "\x1f".join(s.replace("\x1f", " ") for s in fields)


def state_hash(url: str, title: str, nodes: list[DomNode]) -> str:
    """The whole rendered page state: url, title and every visible node."""
    h = hashlib.sha256(f"dom\x1e{url}\x1e{title}\x1e".encode())
    for n in nodes:
        if n.visible:
            h.update((_line(n) + "\x1e").encode())
    return "sha256:" + h.hexdigest()


def element_hash(n: DomNode) -> str:
    """One element's identity and content, ignoring focus and position: scrolling it into view is not a
    change, a new label or value is (`stale_state`)."""
    return "sha256:" + hashlib.sha256(_line(n, with_focus=False, with_frame=False).encode()).hexdigest()


# ------------------------------------------------------------------ result


@dataclass
class DomSnapshot:
    """One perception, kept so `act.execute` can name a candidate by id + state hash (like the app's
    SnapshotStore)."""

    url: str
    title: str
    nodes: list[DomNode]
    viewport: Rect
    state_hash: str
    by_id: dict[str, DomNode]
    focused_secure: bool = False


def snapshot(raw: dict[str, Any]) -> DomSnapshot:
    nodes = [DomNode.from_js(d) for d in raw["nodes"]]
    vp = raw["viewport"]
    sh = state_hash(raw["url"], raw.get("title") or "", nodes)
    return DomSnapshot(
        url=raw["url"],
        title=raw.get("title") or "",
        nodes=nodes,
        viewport=Rect(x=vp["x"], y=vp["y"], w=vp["w"], h=vp["h"]),
        state_hash=sh,
        by_id={candidate_id(n.path): n for n in nodes},
        focused_secure=bool(raw.get("focused_secure")),
    )


def to_candidate(n: DomNode) -> Candidate:
    return Candidate(
        id=candidate_id(n.path),
        role=n.role,
        subrole=n.subrole,
        identifier=n.identifier,
        title=n.title,
        label=n.label,
        value=None if n.secure else n.value,
        value_redacted=True if n.secure else None,
        placeholder=n.placeholder,
        enabled=n.enabled,
        focused=n.focused,
        frame=n.frame,
        path_fingerprint=n.path,
        nearby_text=n.nearby_text or None,
        source=CandidateSource.dom,
    )


def to_result(
    snap: DomSnapshot,
    *,
    bundle_id: str,
    app_name: str,
    pid: int | None,
    timestamp_ms: int,
    goal: str | None = None,
    include_text_bearing: bool = False,
    max_candidates: int | None = None,
    locate_queries: list[ElementQuery] | None = None,
    elapsed_ms: float = 0.0,
    truncated: bool = False,
) -> PerceiveResult:
    located: list[LocateResult] = []
    pinned: list[int] = []
    for q in locate_queries or []:
        best, count = locate(q, snap.nodes)
        if best is not None:
            pinned.append(best)
        located.append(
            LocateResult(
                count=count, candidate_id=candidate_id(snap.nodes[best].path) if best is not None else None
            )
        )
    kept, eligible_count = prune(
        snap.nodes,
        goal,
        snap.viewport,
        include_text_bearing=include_text_bearing,
        max_candidates=max_candidates or MAX_CANDIDATES,
        pinned=pinned,
    )
    cands = [to_candidate(snap.nodes[i]) for i in kept]
    focused = next((c.id for c in cands if c.focused), None)
    return PerceiveResult(
        app=AppInfo(bundle_id=bundle_id, name=app_name, pid=pid),
        window=WindowInfo(title=snap.title, frame=snap.viewport),
        focused_candidate_id=focused,
        url=snap.url,
        timestamp=timestamp_ms,
        state_hash=snap.state_hash,
        candidates=cands,
        secure_fields_present=any(n.secure for n in snap.nodes),
        tree_empty=not snap.nodes,
        stats=PerceiveStats(
            nodes=len(snap.nodes),
            visible=sum(1 for n in snap.nodes if n.visible),
            eligible=eligible_count,
            truncated=truncated,
            elapsed_ms=elapsed_ms,
        ),
        located=located if locate_queries else None,
    )
