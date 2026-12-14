# Eval report: `multi_step` · executor `agent`

> S16 note: the three `hindi_name_email` "check error" lines below were a bug in the checker (it asked for frames past the end of a short movie; the movies were fine). Fixed (offsets clamped to the movie, as the player does) and those three cases re-run on the final code: [PHASE_7_replay_hindi_rerun.md](PHASE_7_replay_hindi_rerun.md), 3/3 in sync.

- **suite:** multi_step
- **executor:** agent
- **finished_at:** 2026-12-14T20:37:51+00:00
- **git:** 95bd466-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 1 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.1667 |
| intent_accuracy | 1 |
| cost_usd | 0.2748 |
| judged | 12 |
| passed | 12 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 59.03 | 68.72 | 12 |
| plan | 4226 | 9579 | 22 |
| selector | 80.78 | 95.14 | 36 |
| second_opinion | 1938 | 2576 | 19 |
| step_perceive | 175.9 | 181.7 | 36 |
| step_act | 33.22 | 165.8 | 36 |
| step_verify | 230.1 | 534.1 | 36 |
| step_step | 742.2 | 982.1 | 36 |
| done_gate | 337.8 | 700.4 | 12 |
| case_wall | 2.14e+04 | 2.528e+04 | 12 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Audit log (ADR-0018)

- Chain verified after each of 12 cases: **all OK**
- Records in the chain at the end: 113
- Cases that left no audit record: 0

## Replay sync (ADR-0019)

- Runs recorded: 9 of 12; `native.hindi_name_email.A` not recorded (RuntimeError: --replay-frames failed: --replay-frames: Error Domain=AVFoundationErrorDomain Code=-11832 "Cannot Open" UserInfo={NSLocalizedFailureReason=This media cannot be used., NSLocalizedDescription=Cannot Open, NSUnderlyingError=0x75f727ef10 {Error Domain=NSOSStatusErrorDomain Code=-12431 "(null)"}}); `native.hindi_name_email.B` not recorded (RuntimeError: --replay-frames failed: --replay-frames: Error Domain=AVFoundationErrorDomain Code=-11832 "Cannot Open" UserInfo={NSLocalizedFailureReason=This media cannot be used., NSLocalizedDescription=Cannot Open, NSUnderlyingError=0x74b1033b70 {Error Domain=NSOSStatusErrorDomain Code=-12431 "(null)"}}); `native.hindi_name_email.C` not recorded (RuntimeError: --replay-frames failed: --replay-frames: Error Domain=AVFoundationErrorDomain Code=-11832 "Cannot Open" UserInfo={NSLocalizedFailureReason=This media cannot be used., NSLocalizedDescription=Cannot Open, NSUnderlyingError=0x79b1837c90 {Error Domain=NSOSStatusErrorDomain Code=-12431 "(null)"}})
- Recordings in sync with their timeline (all checks): **9 of 9**
- Recording files matching the SHA-256 in the audit log: 9 of 9
- Steps of the timeline inside their video: 30 of 30
- Movie duration vs. `ended_ms - started_ms`: max error 1 ms
- Typed values found in the frames at their bench time: **9 of 9 in sync** (lag min 16 / median 68 / max 105 ms)

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.form_fill_save.A` | native | ✅ pass | 23033 |  |
| `native.form_fill_save.B` | native | ✅ pass | 21396 |  |
| `native.form_fill_save.C` | native | ✅ pass | 30403 |  |
| `native.nav_note.A` | native | ✅ pass | 21483 |  |
| `native.nav_note.B` | native | ✅ pass | 23355 |  |
| `native.nav_note.C` | native | ✅ pass | 25280 |  |
| `native.count_then_form.A` | native | ✅ pass | 23522 |  |
| `native.count_then_form.B` | native | ✅ pass | 10368 |  |
| `native.count_then_form.C` | native | ✅ pass | 15697 |  |
| `native.hindi_name_email.A` | native | ✅ pass | 13264 |  |
| `native.hindi_name_email.B` | native | ✅ pass | 12743 |  |
| `native.hindi_name_email.C` | native | ✅ pass | 9320 |  |
