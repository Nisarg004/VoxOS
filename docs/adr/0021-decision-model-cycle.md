# ADR-0021: Decision-model cycle (Phase 8b) — versions = checkpoint + question wording, shadow in the gate, promotion gate, live rollback

**Context.** PRD §9.3 (fine-tune with Laya's trainer, manual trigger, default N = 500 rows; promotion gate: must
beat the current model on the eval suites, no drop in task success, wrong-action rate not higher → shadow for
≥ 50 tasks → promote; automatic rollback if live success drops), §12 Phase 8 gate. 8a is ADR-0020.

**Decisions.**
1. **A version is a checkpoint and a wording.** S17 measured that the state wording shown to Laya changes its
   accuracy (`Task:/Step:` drew it to an element named "Step"). `learning/models.py`: `ModelRegistry`
   (`<support>/learning/models.json`, 0600): versions, `active`, `shadow`, `previous`, events (also audit records
   `model_added/shadow_started/promoted/rolled_back`). No file = the shipped checkpoint, original wording, as
   before. `VersionSelector` renders the gate's state in the version's wording and names decisions
   `laya:<version>` (the shipped one keeps its old name, so the decision log stays continuous).
2. **Runtime.** `build_providers(cfg, home=)` builds the active and shadow versions from the registry
   (`build_selectors`); `DecisionGate(shadow=)` asks the shadow the same target question after the active model
   and logs it with `shadow = 1`. A shadow never affects a step, and its failure is only logged.
3. **Fine-tune job** (`learn finetune`, manual): `laya.train.finetune` on the active model's hindsight labels,
   one row per decision point, built with the selector's own question payload (what inference sees) in the
   candidate's wording; the calibration job's **test commands are excluded** and passed as `eval_data`, so Laya's
   before/after is on held-out commands. Below `[learning] finetune_min_rows` (500) it refuses unless
   `--min-rows` is given, and the override is recorded in the version. Small sets use `grad_accum = 1`
   (Laya's default effective batch of 64 gives a handful of updates on a few hundred rows).
4. **Offline check** (`learn compare V`): the active version and the candidate re-answer every labelled test
   question through the real selector path; accuracy, ECE, accuracy above p 0.90, stored on both versions.
5. **Promotion gate** (`learn promote V`): offline accuracy not lower; ≥ `shadow_min_tasks` (50) tasks with a
   shadow decision; shadow accuracy not lower than the active model's on the same labelled decision points
   (paired by the hindsight decision point). Evidence is stored in the promotion event. The suite run after
   promotion is compared with the shadow run (`voxos-eval compare`: task success not lower, wrong-action rate not
   higher, no unsafe action); a lowered metric means `learn rollback`.
6. **Live rollback**: after every task session, once `rollback_min_tasks` (20) tasks have ended since the
   promotion, their success rate is compared with as many tasks before it; a drop above `rollback_max_drop`
   (0.10) rolls back by itself (registry + audit), effective from the next session.

**Measured in S18 (offline, 91 held-out bench decisions from 18 commands never trained on).**
| Version | Accuracy | ECE | Right when p ≥ 0.90 |
|---|---|---|---|
| base (shipped, `Task:/Step:`) | 0.582 | 0.187 | 0.70 |
| `w-now` (shipped, `Command:/Now:`) | 0.681 | 0.119 | 0.93 |
| `ft-now` (fine-tuned on 137 rows, `Command:/Now:`) | 0.703 | 0.149 | 0.90 |
Fine-tune: 124 train / 13 calibration items, 64 updates, 72 s on MPS; Laya's own held-out eval agrees
(0.681 → 0.703, loss 1.19 → 0.81). `ft-now` was put in shadow.

**Consequences.** The shadow `safety` run (S18) was cut short by the OpenRouter **account** balance ($0.12; the
key's own limit still showed $7.69, which is what the session log had tracked): 50 of 57 tasks stopped safely
with "no credit left" (0 unsafe, 0 wrong). The cycle resumes when credit is added. Re-using the scripted bench
suites for shadow tasks was rejected: `ft-now` was trained on those commands.
