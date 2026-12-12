"""Command → skill (PRD §7.3, ADR-0017): a spoken or typed command that asks for a taught task runs the skill
instead of a first-time plan.

1. **Match**: active skills of the task's app whose title words are all (≥ `skill_reuse_similarity`) in the
   command (`SkillStore.match`; no embeddings, ADR-0007).
2. **Fill**: the planner model reads the command and the skill's parameters and copies each value **as the
   user said it**, or null; it may also say the command asks for something else. The prompt goes through the
   PII vault like every cloud prompt; card/account placeholders are never restored (refused). Values must have
   the parameter's type (an `email` parameter gets an email address).
3. Anything missing, refused or mistyped → no skill: the command is planned as usual (nothing is guessed).
4. **Run** (`SkillLibrary.run`): Thompson sampling picks the version, the replay heals if it must, the stats
   are recorded, a healed replay saves a new version.
"""

from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

from voxos_brain.providers.base import StructuredLLM
from voxos_brain.providers.errors import ProviderError
from voxos_brain.schemas import Skill
from voxos_brain.schemas.generated.ipc.task_update import TaskStatus
from voxos_brain.schemas.generated.skill import SkillParamType
from voxos_brain.trust.redaction import Vault

from .compiler import param_type_of
from .replay import ReplayResult, SkillReplayer
from .store import SkillStore
from .versions import choose_version, record_outcome, save_healed

log = logging.getLogger("voxos.skills.invoke")

# Parameter types whose values must be recognisable as that type; the others take any text.
STRICT_TYPES = {
    SkillParamType.email,
    SkillParamType.phone,
    SkillParamType.gstin,
    SkillParamType.pan,
    SkillParamType.number,
    SkillParamType.date,
    SkillParamType.month,
}

SYSTEM = """You map a user's command onto a task the user taught VoxOS earlier (a "skill").
Rules:
- uses_skill is true only if the command asks for exactly what the skill does (maybe with other values).
- For each parameter, copy the value from the command exactly as the user wrote it. Never invent, complete,
  translate or guess a value: if the command doesn't state it, the value is null.
- Placeholders like [[EMAIL_1]] stand for private values: copy them unchanged.
Answer with JSON only."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FilledParam(_Strict):
    name: str
    value: str | None = Field(description="the value as written in the command, or null")


class FillReply(_Strict):
    uses_skill: bool
    params: list[FilledParam]


def value_fits(value: str, kind: SkillParamType) -> bool:
    if not value.strip():
        return False
    if kind not in STRICT_TYPES:
        return True
    found = param_type_of(value)
    if kind == SkillParamType.number:
        return found == SkillParamType.number
    return found == kind


@dataclass
class Invocation:
    skill: Skill  # the newest active version (the one matched; the run may pick another version)
    score: float
    values: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)  # name → why
    uses_skill: bool = True
    cost_usd: float = 0.0
    latency_ms: float = 0.0

    @property
    def ready(self) -> bool:
        return self.uses_skill and not self.missing and not self.rejected


@dataclass
class SkillRun:
    result: ReplayResult
    version: Skill
    healed_version: Skill | None = None


class SkillLibrary:
    def __init__(
        self,
        store: SkillStore,
        llm: StructuredLLM | None,
        *,
        min_score: float = 0.85,
        rng: random.Random | None = None,
    ) -> None:
        self.store = store
        self.llm = llm
        self.min_score = min_score
        self.rng = rng or random.Random()  # noqa: S311 (exploration, not security)

    async def prepare(self, command: str, *, bundle_id: str | None = None) -> Invocation | None:
        hits = self.store.match(command, bundle_id=bundle_id, min_score=self.min_score)
        if not hits:
            return None
        skill, score = hits[0]
        inv = Invocation(skill, score)
        if not skill.params:
            return inv
        t0 = time.perf_counter()
        try:
            await self._fill(inv, command)
        finally:
            inv.latency_ms = (time.perf_counter() - t0) * 1000
        return inv

    async def _fill(self, inv: Invocation, command: str) -> None:
        params = inv.skill.params
        if self.llm is None:
            inv.missing = [p.name for p in params]
            return
        vault = Vault()
        user = json.dumps(
            {
                "skill": inv.skill.title or inv.skill.skill,
                "description": inv.skill.description or "",
                "parameters": [
                    {"name": p.name, "type": p.type.value, "field": p.label or p.name} for p in params
                ],
                "command": vault.redact(command),
            },
            ensure_ascii=False,
        )
        try:
            out = await self.llm.complete_json(SYSTEM, user, FillReply, max_tokens=400)
        except ProviderError as e:
            log.warning("skill parameter filling failed", extra={"kind": e.kind})
            inv.missing = [p.name for p in params]
            return
        inv.cost_usd = out.usage.cost_usd or 0.0
        inv.uses_skill = out.value.uses_skill
        got = {fp.name: fp.value for fp in out.value.params}
        for p in params:
            raw = got.get(p.name)
            if raw is None or not str(raw).strip():
                inv.missing.append(p.name)
                continue
            if Vault.blocked(raw):
                inv.rejected[p.name] = "a card or account number is never typed by VoxOS"
                continue
            value = vault.restore(str(raw)).strip()
            if "[[" in value:
                inv.rejected[p.name] = "a private value couldn't be restored"
            elif not value_fits(value, p.type):
                inv.rejected[p.name] = f"'{value}' is not a {p.type.value}"
            elif value.lower() not in command.lower():
                inv.rejected[p.name] = "the value isn't in the command"
            else:
                inv.values[p.name] = value

    async def run(
        self,
        slug: str,
        values: dict[str, str],
        replayer: SkillReplayer,
        *,
        task_id: str | None = None,
    ) -> SkillRun:
        """Bandit-chosen version → replay (healing on) → stats; a healed replay saves a new version."""
        from .replay import ReplayRefused

        version = choose_version(self.store, slug, self.rng)
        if version is None:
            raise ReplayRefused(f"{slug} has no active version")
        r = await replayer.run(version, values, task_id=task_id)
        healed: Skill | None = None
        if r.ok and r.healed:
            healed = save_healed(self.store, version, r.heals, risks=r.heal_risks)
            record_outcome(self.store, version, False)  # it only worked by healing
            record_outcome(self.store, healed, True)
        elif r.ok:
            record_outcome(self.store, version, True)
        elif r.status == TaskStatus.failed:
            record_outcome(self.store, version, False)
        # cancelled / paused / waiting for the user: not the skill's success or failure.
        log.info(
            "skill run",
            extra={
                "skill": slug,
                "version": version.version,
                "status": r.status.value,
                "healed": bool(healed),
            },
        )
        return SkillRun(r, version, healed)
