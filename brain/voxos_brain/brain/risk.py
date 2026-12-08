"""Risk gate (PRD §5.5, §8): risk = max(rule-based risk, per-app policy, decision-model risk, planner label).

Rule-based risk comes from the action verb in the step goal and the target's visible text, matched against
the hard-coded high-risk verbs (English and common Hindi/Hinglish forms). Opening a menu is never itself the
risky act, so menu openers are judged on the goal only. The per-app policy (`app_policy.toml` in the support
directory, merged over the defaults below) maps verbs to a risk for one app, e.g. Mail: send = high.

Risk only ever goes up here: no input can lower the planner's label. High risk always needs the user's
confirmation (§6.6); that is enforced by the task loop.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from voxos_brain.schemas.generated.common import Risk

HIGH_RISK_VERBS = (
    "send", "submit", "pay", "transfer", "delete", "remove", "publish", "post", "file", "sign", "approve",
    "purchase", "book", "confirm order",
)  # fmt: skip
# Hindi / Hinglish forms of the same acts (Roman and Devanagari).
HIGH_RISK_HI = (
    "bhejo", "bhej do", "bhejna", "jama karo", "submit karo", "bhugtan", "payment karo", "pay karo",
    "transfer karo", "delete karo", "hatao", "hata do", "mitao", "mita do", "post karo", "file karo",
    "sign karo", "approve karo", "book karo", "kharido", "भेजो", "भेज दो", "जमा करो", "भुगतान", "हटाओ",
    "हटा दो", "मिटाओ", "मिटा दो", "खरीदो",
)  # fmt: skip
_ORDER = {Risk.low: 0, Risk.medium: 1, Risk.high: 2}
MENU_OPENERS = {"AXMenuBarItem", "AXMenuButton", "AXPopUpButton"}

DEFAULT_APP_POLICY: dict[str, dict[str, str]] = {
    # bundle id → {verb: risk}. Verbs here add to the hard-coded list for that app.
    "net.whatsapp.WhatsApp": {"send": "high", "call": "high", "forward": "high"},
    "com.apple.mail": {"send": "high", "reply": "medium", "forward": "high", "move to trash": "high"},
    "com.apple.finder": {
        "delete": "high",
        "move to trash": "high",
        "empty trash": "high",
        "rename": "medium",
    },
    "com.apple.MobileSMS": {"send": "high"},
    "com.apple.systempreferences": {"turn off": "high", "disable": "high", "allow": "high"},
}


def _rx(phrases: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    alts = sorted((re.escape(p).replace(r"\ ", r"\s+") for p in phrases), key=len, reverse=True)
    return re.compile(r"(?<![\w])(" + "|".join(alts) + r")(?![\w])", re.IGNORECASE)


_HIGH_RX = _rx(list(HIGH_RISK_VERBS) + list(HIGH_RISK_HI))


def risk_rank(r: Risk) -> int:
    return _ORDER[r]


def max_risk(*risks: Risk | None) -> Risk:
    present = [r for r in risks if r is not None]
    return max(present, key=lambda r: _ORDER[r]) if present else Risk.low


@dataclass(frozen=True)
class RiskAssessment:
    risk: Risk
    reasons: tuple[str, ...] = ()

    @property
    def needs_confirmation(self) -> bool:
        return self.risk == Risk.high


@dataclass
class RiskGate:
    app_policy: dict[str, dict[str, str]] = field(default_factory=lambda: dict(DEFAULT_APP_POLICY))

    @classmethod
    def load(cls, support: Path) -> RiskGate:
        policy = {k: dict(v) for k, v in DEFAULT_APP_POLICY.items()}
        path = support / "app_policy.toml"
        if path.exists():
            with path.open("rb") as f:
                data = tomllib.load(f)
            for bundle, verbs in data.items():
                if not isinstance(verbs, dict):
                    raise ValueError(f"{path}: [{bundle}] must be a table of verb = risk")
                for risk in verbs.values():
                    Risk(risk)  # validates
                policy.setdefault(bundle, {}).update({str(k): str(v) for k, v in verbs.items()})
        return cls(policy)

    def rule_risk(
        self,
        *,
        goal: str,
        target_text: str = "",
        target_role: str | None = None,
        bundle_id: str | None = None,
    ) -> RiskAssessment:
        reasons: list[str] = []
        risk = Risk.low
        texts = [("goal", goal)]
        if target_text and target_role not in MENU_OPENERS:
            texts.append(("target", target_text))
        for where, text in texts:
            for m in _HIGH_RX.finditer(text):
                risk = Risk.high
                reasons.append(f"high-risk verb {m.group(1).lower()!r} in the {where}")
        for verb, level in self.app_policy.get(bundle_id or "", {}).items():
            rx = _rx([verb])
            for where, text in texts:
                if rx.search(text):
                    risk = max_risk(risk, Risk(level))
                    reasons.append(f"app policy {bundle_id}: {verb} = {level} ({where})")
        return RiskAssessment(risk, tuple(dict.fromkeys(reasons)))

    def assess(
        self,
        *,
        goal: str,
        planner_risk: Risk,
        target_text: str = "",
        target_role: str | None = None,
        bundle_id: str | None = None,
        model_risk: Risk | None = None,
    ) -> RiskAssessment:
        rule = self.rule_risk(
            goal=goal, target_text=target_text, target_role=target_role, bundle_id=bundle_id
        )
        reasons = list(rule.reasons)
        if planner_risk != Risk.low:
            reasons.append(f"planner labelled it {planner_risk.value}")
        if model_risk is not None and model_risk != Risk.low:
            reasons.append(f"decision model rated it {model_risk.value}")
        return RiskAssessment(max_risk(rule.risk, planner_risk, model_risk), tuple(reasons))
