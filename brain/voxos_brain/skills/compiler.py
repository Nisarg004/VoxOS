"""Skill compiler (PRD §7.2 step 3, ADR-0016): a teach recording → a draft skill of step contracts.

Pure and deterministic (no model calls). Rules, in order:
- Other apps' and unsupported actions are dropped with a warning.
- A click on a popup followed by a click on a menu item fuses into `select_option`.
- Typed values and picked options become parameters (named from the field, typed by pattern); their demo
  values are kept as examples and replaced by `{name}` placeholders wherever they show up in a postcondition.
- Postconditions come from the observed after-state, strongest first (ADR-0016 §3).
- Narration labels the action that follows it; other steps get an automatic label.
- Risk comes from the same rule-based policy as planned steps (`brain/risk`).
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from voxos_brain.brain.risk import RiskGate, max_risk
from voxos_brain.schemas import Skill, Step
from voxos_brain.schemas.generated.common import (
    Action,
    ActionTarget,
    ActionType,
    Condition,
    ConditionType,
    ElementQuery,
    Fingerprint,
    Risk,
)
from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent, TeachEventKind
from voxos_brain.schemas.generated.skill import (
    SkillApp,
    SkillParam,
    SkillParamType,
    SkillPermissions,
    SkillProvenance,
    SkillStats,
    SkillStatus,
)
from voxos_brain.schemas.generated.step import OnFail

from .recording import Narration, Recording

# Openers whose value is the chosen option (a picker): opener + menu item = select_option. An action menu
# (AXMenuButton: "Actions ▸ Export") has no value, so its two clicks stay clicks.
POPUPS = {"AXPopUpButton", "AXComboBox"}
TEXT_INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
TOGGLE_ROLES = {"AXCheckBox", "AXSwitch", "AXToggle"}
SECURE_SUBROLE = "AXSecureTextField"
# Narration spoken up to this long before an action still labels it (people talk, then click).
NARRATION_SLACK_MS = 600
# Shorter demo values are not replaced inside postcondition texts (a "1" would match everywhere).
MIN_SUBSTITUTE_LEN = 3
MAX_TEXT_POST_LEN = 120

_PATTERNS: list[tuple[SkillParamType, re.Pattern[str]]] = [
    (SkillParamType.email, re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")),
    (SkillParamType.gstin, re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")),
    (SkillParamType.pan, re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")),
    (SkillParamType.phone, re.compile(r"^(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}$")),
    (SkillParamType.date, re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})$")),
    (
        SkillParamType.month,
        re.compile(
            r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{4}-\d{2}|\d{2}/\d{4})$",
            re.IGNORECASE,
        ),
    ),
    (SkillParamType.number, re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?$")),
]


def param_type_of(value: str) -> SkillParamType:
    v = value.strip()
    for kind, rx in _PATTERNS:
        if rx.match(v):
            return kind
    return SkillParamType.string


def slug(text: str, *, fallback: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:limit].strip("_")
    return s or fallback


@dataclass
class CompileResult:
    skill: Skill
    warnings: list[str] = field(default_factory=list)
    # Per step id: why the user should look at it in the review card.
    step_warnings: dict[str, str] = field(default_factory=dict)
    # Per step id: the parameters it uses.
    step_params: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class _Draft:
    kind: str  # click | double_click | right_click | set_value | select | key_combo | secure
    event: TeachEvent
    item: TeachEvent | None = None  # the menu item of a fused select
    narration: list[str] = field(default_factory=list)

    @property
    def t_ms(self) -> int:
        return self.event.t_ms


class _Params:
    def __init__(self) -> None:
        self.by_value: dict[str, str] = {}
        self.params: list[SkillParam] = []

    def add(self, value: str, label: str) -> str | None:
        if not value.strip():
            return None  # clearing a field is not a parameter
        if value in self.by_value:
            return self.by_value[value]
        base = slug(label, fallback="value", limit=30)
        name, n = base, 1
        used = {p.name for p in self.params}
        while name in used:
            n += 1
            name = f"{base}_{n}"
        self.by_value[value] = name
        self.params.append(SkillParam(name=name, type=param_type_of(value), label=label, example=value))
        return name


_TEXT_ROLES = {"AXStaticText", "AXCell", "AXHeading"}


def _fp(e: TeachEvent) -> Fingerprint:
    """The target's fingerprint. A static text keeps its text in AXValue: it becomes the title, so the step
    has a readable goal and the element can be re-found (or healed, ADR-0017) by its text."""
    assert e.target is not None
    fp = e.target.fingerprint
    v = (e.target.value or "").strip()
    if fp.role in _TEXT_ROLES and not (fp.title or fp.label) and v and len(v) <= MAX_TEXT_POST_LEN:
        return fp.model_copy(update={"title": v})
    return fp


def _label_of(fp: Fingerprint) -> str:
    return fp.label or fp.title or (fp.near_text[0] if fp.near_text else None) or fp.identifier or "the field"


def _text_of(fp: Fingerprint) -> str:
    return (
        fp.title
        or fp.label
        or (fp.near_text[0] if fp.near_text else None)
        or fp.identifier
        or fp.role
        or "it"
    )


def _is_toggle(fp: Fingerprint) -> bool:
    return fp.role in TOGGLE_ROLES or fp.subrole in ("AXSwitch", "AXToggle")


def _drafts(events: list[TeachEvent]) -> list[_Draft]:
    out: list[_Draft] = []
    i = 0
    while i < len(events):
        e = events[i]
        nxt = events[i + 1] if i + 1 < len(events) else None
        if e.target is None and e.kind not in (TeachEventKind.key_combo,):
            i += 1
            continue
        if (
            e.kind == TeachEventKind.click
            and _fp(e).role in POPUPS
            and nxt is not None
            and nxt.kind == TeachEventKind.click
            and nxt.target is not None
            and _fp(nxt).role == "AXMenuItem"
            and _text_of(_fp(nxt)) != "it"
        ):
            out.append(_Draft("select", e, item=nxt))
            i += 2
            continue
        kind = {
            TeachEventKind.click: "click",
            TeachEventKind.double_click: "double_click",
            TeachEventKind.right_click: "right_click",
            TeachEventKind.set_value: "set_value",
            TeachEventKind.key_combo: "key_combo",
            TeachEventKind.secure_focus: "secure",
        }[e.kind]
        out.append(_Draft(kind, e))
        i += 1
    return out


def _align(drafts: list[_Draft], narration: Iterable[Narration]) -> list[str]:
    """Attach each narration to the first action at or after it. Returns what was said after the last one."""
    trailing: list[str] = []
    for n in sorted(narration, key=lambda n: n.t_start_ms):
        text = n.text.strip()
        if not text:
            continue
        d = next((d for d in drafts if d.t_ms >= n.t_start_ms - NARRATION_SLACK_MS), None)
        if d is None:
            trailing.append(text)
        else:
            d.narration.append(text)
    return trailing


def _query(fp: Fingerprint) -> ElementQuery:
    return ElementQuery(fingerprint=fp)


def _observed_post(e: TeachEvent, target: Fingerprint | None) -> tuple[Condition, str | None]:
    """The strongest postcondition the after-state supports, and a warning when it is a weak one."""
    a = e.after
    if a is not None:
        own_id = target.identifier if target else None
        for fp in a.appeared or []:
            if fp.identifier and fp.identifier != own_id:
                # The text is kept too (it doesn't constrain the identifier match): if an app update renames
                # the identifier, self-healing re-finds the element by it (ADR-0017).
                short = {
                    k: v
                    for k, v in (("title", fp.title), ("label", fp.label))
                    if v and len(v) <= MAX_TEXT_POST_LEN
                }
                query = _query(Fingerprint(identifier=fp.identifier, role=fp.role, **short))
                if "title" in short:
                    # The element must also show this text, so an element left over from an earlier run
                    # ("Saved: Kiran Rao" before the next save) doesn't pass for this one.
                    query = query.model_copy(update={"title_contains": short["title"]})
                return Condition(type=ConditionType.element_exists, query=query), None
        for text in a.appeared_text or []:
            t = text.strip()
            if t and len(t) <= MAX_TEXT_POST_LEN:
                return Condition(
                    type=ConditionType.element_exists, query=ElementQuery(title_contains=t)
                ), None
        for fp in a.appeared or []:
            if fp.title and len(fp.title) <= MAX_TEXT_POST_LEN:
                return Condition(
                    type=ConditionType.element_exists, query=ElementQuery(title_contains=fp.title)
                ), None
        if target is not None and a.target_present is False:
            return Condition(type=ConditionType.element_absent, query=_query(target)), None
        if e.before_hash and a.state_hash and e.before_hash == a.state_hash:
            return Condition(type=ConditionType.screen_changed), "Nothing visible changed after this step."
    return Condition(type=ConditionType.screen_changed), "VoxOS can only check that the screen changed here."


def _substitute(text: str, examples: list[tuple[str, str]]) -> str:
    for value, name in examples:
        if len(value) >= MIN_SUBSTITUTE_LEN and value in text and text != f"{{{name}}}":
            text = text.replace(value, f"{{{name}}}")
    return text


def _substitute_condition(c: Condition | None, examples: list[tuple[str, str]]) -> Condition | None:
    if c is None:
        return None
    upd: dict[str, object] = {}
    if c.value is not None:
        upd["value"] = _substitute(c.value, examples)
    if c.query is not None:
        q: dict[str, object] = {}
        if c.query.title_contains is not None:
            q["title_contains"] = _substitute(c.query.title_contains, examples)
        fp = c.query.fingerprint
        if fp is not None and (fp.title or fp.label):
            q["fingerprint"] = fp.model_copy(
                update={
                    "title": _substitute(fp.title, examples) if fp.title else None,
                    "label": _substitute(fp.label, examples) if fp.label else None,
                }
            )
        if q:
            upd["query"] = c.query.model_copy(update=q)
    return c.model_copy(update=upd) if upd else c


PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def compile_recording(
    rec: Recording,
    *,
    title: str | None = None,
    risk_gate: RiskGate | None = None,
    now_ms: int | None = None,
) -> CompileResult:
    gate = risk_gate or RiskGate()
    warnings: list[str] = []
    usable: list[TeachEvent] = []
    for e in rec.ordered():
        if e.kind == TeachEventKind.other_app:
            warnings.append(
                f"An action in another app ({e.note or e.bundle_id or 'unknown'}) was not recorded."
            )
        elif e.kind == TeachEventKind.unsupported:
            warnings.append(f"Not recorded: {e.note or 'an action VoxOS cannot repeat yet'}.")
        else:
            usable.append(e)
    # The recorder reports the first click of a double-click on its own: keep only the double-click.
    merged: list[TeachEvent] = []
    for e in usable:
        prev = merged[-1] if merged else None
        if (
            e.kind == TeachEventKind.double_click
            and prev is not None
            and prev.kind == TeachEventKind.click
            and prev.target is not None
            and e.target is not None
            and prev.target.fingerprint == e.target.fingerprint
        ):
            merged[-1] = e.model_copy(update={"before_hash": prev.before_hash})
        else:
            merged.append(e)
    # A click into a text field just before typing into it only gave it the focus: the set_value does that.
    merged = [
        e
        for i, e in enumerate(merged)
        if not (
            e.kind == TeachEventKind.click
            and e.target is not None
            and e.target.fingerprint.role in TEXT_INPUTS
            and i + 1 < len(merged)
            and merged[i + 1].kind == TeachEventKind.set_value
            and merged[i + 1].target is not None
            and merged[i + 1].target.fingerprint == e.target.fingerprint  # type: ignore[union-attr]
        )
    ]
    drafts = _drafts(merged)
    if not drafts:
        raise ValueError(f"nothing was recorded in {rec.app_name}")
    trailing = _align(drafts, rec.narration)

    params = _Params()
    steps: list[Step] = []
    step_warnings: dict[str, str] = {}
    fingerprints: dict[str, Fingerprint] = {}
    for i, d in enumerate(drafts, start=1):
        sid = f"s{i}"
        e = d.event
        target = _fp(e) if e.target is not None else None
        pre: Condition | None = None
        warn: str | None = None
        if d.kind == "set_value":
            assert target is not None
            label = _label_of(target)
            value = e.value or ""
            name = params.add(value, label)
            shown = f"{{{name}}}" if name else value
            action = Action(type=ActionType.set_value, target=ActionTarget(fingerprint=target), value=shown)
            after = e.after.target_value if e.after else None
            if after is None or after == value:
                post = Condition(type=ConditionType.element_value_equals, query=_query(target), value=shown)
            else:
                post = Condition(type=ConditionType.element_exists, query=_query(target))
                warn = (
                    f"The field showed {after!r} after typing; VoxOS will only check that the field is there."
                )
            auto = f"Type {label}"
        elif d.kind == "select":
            assert target is not None and d.item is not None
            label = _label_of(target)
            option = _text_of(_fp(d.item))
            name = params.add(option, label)
            shown = f"{{{name}}}" if name else option
            action = Action(
                type=ActionType.select_option, target=ActionTarget(fingerprint=target), value=shown
            )
            post = Condition(type=ConditionType.element_value_equals, query=_query(target), value=shown)
            auto = f"Set {label} to {shown}"
        elif d.kind == "secure":
            assert target is not None
            action = Action(type=ActionType.focus, target=ActionTarget(fingerprint=target))
            post = Condition(type=ConditionType.element_exists, query=_query(target))
            auto = f"Type the {_label_of(target).lower()} yourself (VoxOS never types passwords)"
            d.narration = []  # the handoff wording is fixed: the user must know VoxOS won't type it
        elif d.kind == "key_combo":
            keys = list(e.keys or [])
            action = Action(
                type=ActionType.key_combo,
                keys=keys,
                bundle_id=rec.bundle_id,
                target=ActionTarget(fingerprint=target) if target is not None else None,
            )
            post, warn = _observed_post(e, target)
            auto = f"Press {'+'.join(keys)}"
        else:
            assert target is not None
            action = Action(type=ActionType(d.kind), target=ActionTarget(fingerprint=target))
            before = e.target.value if e.target is not None else None
            after = e.after.target_value if e.after else None
            if _is_toggle(target) and after is not None and after != before:
                if before is not None:
                    pre = Condition(
                        type=ConditionType.element_value_equals, query=_query(target), value=before
                    )
                post = Condition(type=ConditionType.element_value_equals, query=_query(target), value=after)
                auto = f"Turn {'on' if after in ('1', 'true') else 'off'} {_text_of(target)}"
            else:
                post, warn = _observed_post(e, target)
                verb = {"click": "Click", "double_click": "Double-click", "right_click": "Right-click"}[
                    d.kind
                ]
                auto = f"{verb} {_text_of(target)}"
        if e.target is not None and e.target.hit_checked is False:
            warn = "VoxOS wasn't sure which element you clicked here; check this step."
        goal = "; ".join(d.narration) or auto
        assess = gate.rule_risk(
            goal=f"{goal} {auto}" if d.narration else goal,
            target_text=_text_of(target) if target else "",
            target_role=target.role if target else None,
            bundle_id=rec.bundle_id,
        )
        steps.append(
            Step(
                id=sid,
                goal=goal,
                precondition=pre,
                action=action,
                postcondition=post,
                risk=assess.risk,
                reversible=assess.risk == Risk.low,
                on_fail=OnFail.escalate_tier,
            )
        )
        if target is not None:
            fingerprints[sid] = target
        if warn:
            step_warnings[sid] = warn

    # Demo values that show up in observed texts become placeholders there too ("Saved: Kiran Rao").
    examples = sorted(
        ((p.example or "", p.name) for p in params.params), key=lambda x: len(x[0]), reverse=True
    )
    steps = [
        s.model_copy(
            update={
                "postcondition": _substitute_condition(s.postcondition, examples),
                "precondition": _substitute_condition(s.precondition, examples),
            }
        )
        for s in steps
    ]
    step_params = {
        s.id: sorted(
            set(PLACEHOLDER.findall(f"{s.action.value or ''} {s.goal} {s.postcondition.model_dump_json()}"))
        )
        for s in steps
    }
    narrated = [n.text.strip() for n in sorted(rec.narration, key=lambda n: n.t_start_ms) if n.text.strip()]
    name_title = title or (narrated[0] if narrated else f"Task in {rec.app_name}")
    skill = Skill(
        skill=slug(name_title, fallback="taught_task"),
        version=1,
        title=name_title,
        description=" · ".join(narrated + [t for t in trailing if t not in narrated]) or None,
        app=SkillApp(bundle_id=rec.bundle_id, url_pattern=rec.url),
        params=params.params,
        steps=steps,
        fingerprints=fingerprints,
        stats=SkillStats(runs=0, successes=0, consecutive_failures=0, success_rate=None, last_healed=None),
        permissions=SkillPermissions(apps=[rec.bundle_id], max_risk=max_risk(*(s.risk for s in steps))),
        provenance=SkillProvenance(taught_by="user", created_at=now_ms or int(time.time() * 1000)),
        status=SkillStatus.draft,
    )
    return CompileResult(skill, warnings, step_warnings, {k: v for k, v in step_params.items() if v})


def is_handoff_step(step: Step) -> bool:
    """A secure field the user types into themselves during replay (ADR-0016 §3)."""
    t = step.action.target
    fp = t.fingerprint if t is not None else None
    return step.action.type == ActionType.focus and fp is not None and fp.subrole == SECURE_SUBROLE
