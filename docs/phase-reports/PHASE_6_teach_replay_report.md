# Eval report: `teach_replay` · executor `teach`

- **suite:** teach_replay
- **executor:** teach
- **finished_at:** 2026-12-12T14:07:08+00:00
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
| intervention_rate | n/a |
| intent_accuracy | n/a |
| cost_usd | n/a |
| judged | 10 |
| passed | 10 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| replay_total | 1650 | 3336 | 10 |
| step_perceive | 166.7 | 174.6 | 21 |
| step_act | 5.018 | 36.91 | 21 |
| step_verify | 170.1 | 351.2 | 21 |
| step_step | 627.9 | 802 | 21 |
| case_wall | 6702 | 2.393e+04 | 10 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.95 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `teach.add_client` | native | ✅ pass | 23931 |  |
| `teach.name_email` | native | ✅ pass | 10965 |  |
| `teach.set_category` | native | ✅ pass | 7646 |  |
| `teach.search_clients` | native | ✅ pass | 9601 |  |
| `teach.sort_by_amount` | native | ✅ pass | 6570 |  |
| `teach.sync_off` | native | ✅ pass | 6656 |  |
| `teach.autosave_on` | native | ✅ pass | 4411 |  |
| `teach.export` | native | ✅ pass | 6680 |  |
| `teach.flag_context` | native | ✅ pass | 6702 |  |
| `teach.note` | native | ✅ pass | 11642 |  |
