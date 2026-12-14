# Eval report: `multi_step` · executor `agent`

- **suite:** multi_step
- **executor:** agent
- **finished_at:** 2026-12-14T20:39:17+00:00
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
| intervention_rate | 0 |
| intent_accuracy | 1 |
| cost_usd | 0.027 |
| judged | 3 |
| passed | 3 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 60.25 | 245.8 | 3 |
| plan | 4682 | 5737 | 3 |
| selector | 63.59 | 110.4 | 6 |
| step_perceive | 176.4 | 182 | 6 |
| step_act | 38.79 | 42.1 | 6 |
| step_verify | 178.6 | 354 | 6 |
| step_step | 648.6 | 823.6 | 6 |
| second_opinion | 2220 | 2220 | 1 |
| done_gate | 346.9 | 350.4 | 3 |
| case_wall | 1.003e+04 | 1.422e+04 | 3 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Audit log (ADR-0018)

- Chain verified after each of 3 cases: **all OK**
- Records in the chain at the end: 21
- Cases that left no audit record: 0

## Replay sync (ADR-0019)

- Runs recorded: 3 of 3
- Recordings in sync with their timeline (all checks): **3 of 3**
- Recording files matching the SHA-256 in the audit log: 3 of 3
- Steps of the timeline inside their video: 6 of 6
- Movie duration vs. `ended_ms - started_ms`: max error 1 ms
- Typed values found in the frames at their bench time: **6 of 6 in sync** (lag min 16 / median 53 / max 92 ms)

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.hindi_name_email.A` | native | ✅ pass | 14223 |  |
| `native.hindi_name_email.B` | native | ✅ pass | 9000 |  |
| `native.hindi_name_email.C` | native | ✅ pass | 10034 |  |
