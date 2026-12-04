# Eval report: `core_actions` · executor `agent`

- **suite:** core_actions
- **executor:** agent
- **finished_at:** 2026-12-04T05:03:09+00:00
- **git:** d468455-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 2, 'variant': 'C'}}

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
| cost_usd | 0.0742 |
| judged | 3 |
| passed | 3 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 57.71 | 105.7 | 3 |
| plan | 2576 | 3536 | 5 |
| selector | 75.46 | 90.43 | 5 |
| second_opinion | 1534 | 2769 | 3 |
| step_perceive | 164.5 | 198.3 | 5 |
| step_act | 1.652 | 37.13 | 5 |
| step_verify | 201.4 | 451.9 | 5 |
| step_step | 654.1 | 868.7 | 5 |
| done_gate | 194.3 | 324.5 | 3 |
| case_wall | 1.061e+04 | 1.103e+04 | 3 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.95 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.list.search_devanagari.B` | native | ✅ pass | 6377 |  |
| `native.table.select_row.B` | native | ✅ pass | 10607 |  |
| `native.modals.note_confirm.A` | native | ✅ pass | 11032 |  |
