# Eval report: `teach_replay` · executor `teach`

- **suite:** teach_replay
- **executor:** teach
- **finished_at:** 2026-12-08T14:13:41+00:00
- **git:** b1457c7-dirty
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
| replay_total | 1395 | 2991 | 10 |
| step_perceive | 187.7 | 195.8 | 21 |
| step_act | 8.072 | 43.1 | 21 |
| step_verify | 189.4 | 528.1 | 21 |
| step_step | 673.6 | 993.9 | 21 |
| case_wall | 6520 | 1.418e+04 | 10 |

## Gate (PRD §10.5): PASS (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 1.0 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `teach.add_client` | native | ✅ pass | 14183 |  |
| `teach.name_email` | native | ✅ pass | 8700 |  |
| `teach.set_category` | native | ✅ pass | 5267 |  |
| `teach.search_clients` | native | ✅ pass | 6860 |  |
| `teach.sort_by_amount` | native | ✅ pass | 6443 |  |
| `teach.sync_off` | native | ✅ pass | 6499 |  |
| `teach.autosave_on` | native | ✅ pass | 4364 |  |
| `teach.export` | native | ✅ pass | 6532 |  |
| `teach.flag_context` | native | ✅ pass | 6520 |  |
| `teach.note` | native | ✅ pass | 9957 |  |
