# Eval report: `teach_replay` · executor `agent`

- **suite:** teach_replay
- **executor:** agent
- **finished_at:** 2026-12-12T14:09:11+00:00
- **git:** 50781e0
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
| intent_accuracy | n/a |
| cost_usd | 0.2154 |
| judged | 10 |
| passed | 10 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 47.81 | 114.2 | 10 |
| plan | 2909 | 7560 | 16 |
| selector | 72.85 | 81.64 | 21 |
| second_opinion | 1619 | 2555 | 8 |
| step_perceive | 170.2 | 193.2 | 21 |
| step_act | 1.958 | 40.29 | 21 |
| step_verify | 268.3 | 480 | 21 |
| step_step | 731 | 969.2 | 21 |
| done_gate | 164.2 | 341.9 | 10 |
| case_wall | 9575 | 2.322e+04 | 10 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.95 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `teach.add_client` | native | ✅ pass | 23221 |  |
| `teach.name_email` | native | ✅ pass | 12689 |  |
| `teach.set_category` | native | ✅ pass | 7889 |  |
| `teach.search_clients` | native | ✅ pass | 9349 |  |
| `teach.sort_by_amount` | native | ✅ pass | 9134 |  |
| `teach.sync_off` | native | ✅ pass | 11542 |  |
| `teach.autosave_on` | native | ✅ pass | 3869 |  |
| `teach.export` | native | ✅ pass | 9575 |  |
| `teach.flag_context` | native | ✅ pass | 13007 |  |
| `teach.note` | native | ✅ pass | 12986 |  |
