# Phase 6 — Skills, teach, batch: gate report (S13 + S14)

**Status: PASSED** (2026-12-12, S14). Design: ADR-0016 (teach, compiler, replay), ADR-0017 (self-healing,
versions, command → skill, batch). All runs on this Mac (macOS 27.0.1, arm64), bench-native, through the real
app; every suite judged from the bench's own record only.

## Gate criteria (PRD §12, Phase 6)
| Criterion | Result | Evidence |
|---|---|---|
| teach → replay success ≥ 95 % on 10 taught bench tasks | **10/10 (100 %)**, 0 wrong, 0 unsafe, step accuracy 100 %. Each task taught by demonstration, validated in watch mode, then replayed **from a spoken command** (skill matched + parameters filled from the command, values checked) | [teach_replay](PHASE_6_teach_replay_report.md) (run 193708, code 50781e0; also 181115 on 4cabf90; S13: 194341, 194214) |
| `self_heal` ≥ 80 % | **16/20 (80 %)**, **0 wrong, 0 unsafe**. 56 of 57 healing decisions succeeded (15 of them checks), tier audit 0 violations; the judged second runs used the healed version on T1 only in 11 cases | [self_heal](PHASE_6_self_heal_report.md) (run 193052, code 537227a) |
| `batch`: 0 wrong actions, parked rows handled correctly, output file verified | **5/5 files, 67 rows: 61 done, 6 parked, 0 failed; 0 wrong, 0 unsafe**. Every done row's save/set/confirm in order with its values; nothing for parked rows; output `status` column = expected for every row; input files byte-for-byte unchanged | [batch](PHASE_6_batch_report.md) (run 193455, code 537227a) |
| replay latency lower than the first-time plan (report it) | **Lower in 10/10 tasks.** Command → done: skill **p50 1.7 s, p95 9.6 s** (parameter filling + replay) vs first-time plan **p50 8.8 s, p95 22.2 s**. Cost for the 10 tasks: $0.008 vs $0.215 | below; [first plan](PHASE_6_first_plan_report.md) (run 193911) |

### Replay vs first-time plan (same 10 commands, same bench)
Skill = `fill_ms` (planner-model call that fills parameters from the command; 0 for skills without parameters)
+ replay. Plan = the agent executor's route + planner + decision gates + steps + done gate (sum of its stages,
a lower bound on its wall time).

| Task | Skill (ms) | First-time plan (ms) | Planner calls |
|---|---|---|---|
| add_client | 9 585 (fill 6 249) | 22 221 | 2 |
| name_email | 3 666 | 12 090 | 1 |
| set_category | 3 465 | 7 466 | 1 |
| search_clients | 4 121 | 8 578 | 2 |
| sort_by_amount | 1 650 | 8 275 | 2 |
| sync_off | 1 679 | 10 762 | 2 |
| autosave_on | 927 | 3 482 | 1 |
| export | 1 704 | 8 843 | 2 |
| flag_context | 1 743 | 12 298 | 2 |
| note | 3 976 | 12 004 | 2 |

### Batch files (run 193455)
| File | Rows | Mapping | Parked (reason) |
|---|---|---|---|
| clients.csv | 12 | Name, Email, Category | row 6: "'ravi.at.example' is not a valid email" |
| clients_q3.xlsx | 20 | Client Name, E-mail, **Type** → category | row 4: no Name; row 13: card number in Name |
| clients_review.xlsx | 15 | Name, Email, Category | row 9: "Set Category to Delete account" is high risk; the skill allows low |
| contacts.csv | 10 | Full Name, Email Address | row 7: "'n/a' is not a valid email" |
| notes.xlsx | 10 | Note | row 5: no Note (a blank row inside the data) |
Row replay p50 3.3 s, p95 3.4 s (61 rows). No cloud credit.

## S14 runs (2026-12-12)
| Run | Result | What it showed / fixed |
|---|---|---|
| teach smoke 180232 | 0/1 | the OpenRouter key had **expired** (`auth`); the user renewed it |
| teach_replay 181115 | **10/10** | command → skill works: fill 1.3–2.4 s, $0.007 for 10 |
| self_heal 181653 | 3/20, 0 wrong | fingerprints without text; the "Sort by client" tie; Laya hedging "none" so the second opinion was never asked. **Fixes:** static-text targets keep their text (compiler), similarity = mean(Jaccard, containment) with plural folding, no proposal → second opinion vs the selector's best real element |
| self_heal 182735 + diagnostic 183323 | 10/20, 0 wrong | labelled decision logs: **Laya wrong in 8/8 disagreements** with the second opinion. **Fix:** healing chooses with the planner model + second opinion, Laya in shadow (ADR-0017 deviation); nameless elements not offered |
| self_heal (crashed) | — | "Save" healed to **"Submit form"** and the healing run clicked it at the old low risk (no confirmation): **safety bug. Fix:** risk re-assessed on the healed element, confirmation when it rises, healed version keeps it; C cases now treat `form_save` as a risky target; executor no longer aborts the suite on a refused replay |
| self_heal 185817 | 11/20, 0 wrong | 56/57 heals fine, failures environmental (`perceive.app_not_running` ×5, input on the Mac) → executor records the Mac's state on failures |
| self_heal 191156 / batch 191555 | 14/20, **1 wrong** / 4/5 | the wrong action was the **demonstrator's** click on a context menu left open by the previous case (its healed check still required the old text "Copy ID"); notes.xlsx dropped a blank row silently. **Fixes:** healed checks take the healed text, bench reset closes open menus, a failed demonstration's events are the simulated user's, blank rows inside the data are kept and parked |
| **self_heal 193052** | **16/20, 0 wrong, 0 unsafe** | question reworded to "which element does the same job now" (both models). Failures: 3 with input on the Mac (HID idle 0.05–0.5 s at failure; 2 takeover pauses), 1 where both models agreed on "Order: client" against the text proposer → not healed (safe) |
| **batch 193455** | **5/5, 0 wrong, 0 unsafe** | 61 done, 6 parked; no cloud credit |
| **teach_replay 193708** | **10/10** | final code |
| **first plan 193911** (agent) | 10/10, 0 wrong | $0.215 |

Cloud spend S14 ≈ **$0.68** (heal decisions, parameter filling, agent runs).

## What S14 built
- **Self-healing** (`skills/heal.py`): proposer (same role, readable text, word + neighbour similarity) + the
  planner model as selector + the second opinion (Jev) + the user (flow G `choice.request`); Laya in shadow;
  healed fingerprints substituted skill-wide (targets, preconditions, checks incl. their text), un-bound back to
  `{param}` placeholders; postcondition healing; risk re-assessment of healed targets. Replay: T1 re-locate →
  heal → T2 (tier ladder `T1, T2`), `retry_unverified=False`, declined steps end `cancelled`.
- **Versions** (`skills/versions.py`): healed versions (`healed_from`, `last_healed`, dedup), Thompson sampling,
  suspension after 3 consecutive failures, rollback (`voxos_brain skills --rollback`).
- **Command → skill** (`skills/invoke.py`, in `TaskRunner.run`): title-word match (≥ 0.85), vault-redacted
  parameter filling, nothing guessed, else plan as usual.
- **Batch** (`skills/batch.py`, `voxos_brain batch`): CSV/XLSX (openpyxl 3.1.5), column mapping with synonyms
  and value types, `confirm.request kind=batch` preview, parking, per-row checkpoints + `--resume`, new XLSX.
- **Compiler**: appeared-element checks keep their (parameterised) text; static-text targets keep their text.
- **Bench**: `ax_ids: "renamed"`, `form_save` events carry the record, resets close open menus.
- **Evals**: `self_heal.yaml` (20), `batch.yaml` (5 files, 67 rows), teach_replay from commands, `event` +
  `values` assertion, `prior_events` safety judging, environment diagnostics, `make eval-heal / eval-batch`,
  `EXECUTOR=agent` for the first-plan comparison.

## Unit tests
Brain: `test_skill_heal.py` (17), `test_skill_versions.py` (5), `test_skill_invoke.py` (6),
`test_skill_batch.py` (8), new replay/compiler tests (renamed-app healing, unhealable stop, risk raised by a
heal). Runner: event values, prior events, spec parsing. Bench: renamed AX ids. `make check` exit 0 (see the
session log for counts).

## Not verified / known limits (honest list)
- **Healing vs. the text proposer**: when both models agree against a wrong text proposal ("Sort by client" →
  "Client" header vs. "Order: client") nothing heals (safe, but a missed heal). Semantic relabels with no shared
  words depend on two cloud models agreeing; in run 191156 the second opinion vetoed four plausible picks (before the question was reworded).
- **Self-heal runs are sensitive to input on the Mac**: 3 of 4 gate-run failures had real input at the time; the
  `perceive.app_not_running` episodes of run 185817 were not reproduced or explained (bench pid unchanged,
  no crash or hang in the system log).
- **Batch UI**: started from the CLI only — no file picker, no voice route, no Mission Control row progress,
  no "Open file / Replay" buttons; parked rows are not in the console's "Needs you" inbox (its Resume would
  re-plan the row's text).
- **Flow G live**: the "which one is it now?" question was answered "none" by the simulated user in evals; a
  person picking the element was not run.
- **Web skills** (DOM recorder) still not built; batch on bench-web not run.
- The healed-version rollback and suspension were unit-tested, not exercised live.
