# Phase 8 — Memory and learning (levels 1–2): report (S17 = 8a; 8b in S18)

**Status: IN PROGRESS.** 8a is done (2026-12-15, S17; ADR-0020). 8b (S18, ADR-0021) built the cycle and ran
the fine-tune and the offline check; the shadow run stopped on the OpenRouter account balance (below). The Phase 8 gate is **not** closed: neither of
its criteria is met yet. Calibration did not measurably improve the held-out reliability curve on the 228 bench
labels available, and the fine-tune → shadow → promote cycle is 8b (S18). All runs on this Mac (macOS 27.0.1,
arm64, M4 Pro); labels judged from the benches' own records.

## Gate criteria (PRD §12, Phase 8)
| Criterion | Result (S17) | Evidence |
|---|---|---|
| calibration measurably improves the reliability curve (ECE before/after) | **Not met yet.** 228 labelled bench decisions; method chosen by 5-fold cross-validation over commands = temperature (T 2.54); on 91 test decisions from 18 held-out commands: ECE **0.1953 → 0.1953**, Brier 0.243 → 0.251; 95 % bootstrap interval of the ECE change **−0.136 to +0.118** (includes 0) | [calibration report](PHASE_8_calibration_bench.md) |
| one fine-tune → shadow → promote cycle on bench data without lowering any suite metric | **In progress.** Fine-tune done (`ft-now`, 72 s); offline on 91 held-out decisions: accuracy 0.582 → **0.703**, ECE 0.187 → 0.149; in shadow. Shadow `safety` run cut short: OpenRouter account balance $0.12 (50/57 tasks stopped safely, 0 unsafe) | ADR-0021 table; run 20261215-025657 (not usable for the gate) |

## What 8a delivered
- **Decision log v2**: the executed option and the data source on every decision; the task loop and the
  bench labeller fill them. Legacy v1 rows can't be labelled (792 decision points: a pass, but not which option).
- **Hindsight labeler**: user pick > executed + passed > a later success on the same question; shadow rows get
  the same label (8b's shadow comparison needs that).
- **Bench labels** (`VOXOS_EVAL_DECISIONS=1`): the gate's own question asked before each scripted step.
  `core_actions` scripted 96/96 and `web_actions` scripted 60/60 still passed with it on (0 wrong, 0 unsafe);
  129 + 99 = **228 labels**, no credit.
- **Calibration job** with cross-validated method choice, a test slice nobody fits or chooses on, a bootstrap
  interval, reliability curves and the §5.4 thresholds against them (`learn calibrate`).
- **Memory store + entity matching**, learning from the user's answers to the planner's questions, the planner's
  `<memory>` section (Vault-redacted), `memory_learned` audit records, Console > Memory with Forget, Privacy &
  data integration (inventory, Delete all, secure deletes).

## Measurements (bench, S17)
| | Result |
|---|---|
| Laya picked the scripted target | **131 / 228 (57 %)**: native 81/129, web 50/99 |
| …among decisions it stated ≥ 0.90 for (test commands) | right **73.8 %** (42 decisions); ≥ 0.75: 70.9 % |
| Confident misses (≥ 0.90, all data) | 30 of 112; **13 picked the bench sidebar row "Step"** |
| Same 228 questions re-asked offline, state wording | `Task:/Step:` (current) 128 · command only 127 · goal only 127 · **`Command:/Now:` 140** |
| Re-asking reproduces the logged pick | 219 / 228 (MPS is not bit-exact) |
| Methods on the test slice (for the record; not used to choose) | none 0.1953 · temperature 0.1953 · binning 0.0872 |

What this says: Laya's stated confidence overstates its accuracy on these screens, but the miscalibration is not
a uniform over-confidence a temperature can fix, and 18 held-out commands are too few to show a gain from
binning under honest selection. The gate never acts on Laya alone (it must agree with the planner; otherwise the
second opinion or the user decides), which these numbers support. The "Step" confusion is a property of the
question's wording; the `Command:/Now:` wording is 8b's first candidate, to go through shadow mode.

## Found and fixed
- v1 decision rows lack the executed option (above): schema v2.
- The memory matcher let a 3-word window ("ko rahul mehta") fuzzy-match a 2-word name before the exact match:
  fuzzy now compares same-length phrases only.
- A choice between "Save" and "Save as draft" would have taught memory a junk phrase: only fuller,
  name-shaped picks teach.
- Method selection on a single 27-decision validation slice chose `none` by noise: replaced by grouped
  cross-validation.

## 8b so far (S18)
- Registry, shadow in the gate, fine-tune job, offline check, promotion gate, live rollback, `voxos-eval compare`
  (unit-tested: `test_cycle.py`, `test_compare.py`).
- Offline (held-out commands): base 0.582 / ECE 0.187; wording only `w-now` 0.681 / 0.119; fine-tuned `ft-now`
  0.703 / 0.149. Accuracy above p 0.90: 0.70 → 0.93 (`w-now`) / 0.90 (`ft-now`).
- The shadow run: 7 tasks planned before the account ran out; their shadow decisions are logged but far below
  the 50 tasks the gate needs.

## Not verified (carried to 8b or later)
- Memory learning live with the real planner (unit-tested through the task loop with a scripted planner).
- Console > Memory clicked through by a person.
- Calibration on live labels (8b's `safety` runs will log v2 decisions).
