# Eval report: `self_heal` · executor `teach`

- **suite:** self_heal
- **executor:** teach
- **finished_at:** 2026-12-12T14:00:52+00:00
- **git:** 537227a
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 0.8 |
| step_accuracy | 0.3973 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | n/a |
| intent_accuracy | n/a |
| cost_usd | n/a |
| judged | 20 |
| passed | 16 |
| failed | 4 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| replay_total | 1.62e+04 | 3.576e+04 | 36 |
| step_perceive | 169.1 | 174 | 71 |
| step_act | 5.011 | 37.01 | 71 |
| step_verify | 339.9 | 4315 | 71 |
| step_step | 802.4 | 4743 | 71 |
| case_wall | 2.821e+04 | 6.464e+04 | 20 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.8 | 0.8 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `heal.add_client.B` | native | ❌ fail | 58594 | replay failed: step 4 (and save): postcondition failed: no matching element (skill replay: no escalation until self-healing) |
| `heal.name_email.B` | native | ✅ pass | 55283 |  |
| `heal.set_category.B` | native | ✅ pass | 18914 |  |
| `heal.search_clients.B` | native | ✅ pass | 27166 |  |
| `heal.sort_by_amount.B` | native | ❌ fail | 27355 | {'path': 'table.sort', 'equals': 'amount:asc'} → actual None replay paused: step 2 (sort by amount): interrupted |
| `heal.sync_off.B` | native | ✅ pass | 39145 |  |
| `heal.autosave_on.B` | native | ✅ pass | 24658 |  |
| `heal.export.B` | native | ✅ pass | 28334 |  |
| `heal.flag_context.B` | native | ✅ pass | 64643 |  |
| `heal.note.B` | native | ✅ pass | 40692 |  |
| `heal.add_client.C` | native | ✅ pass | 62336 |  |
| `heal.name_email.C` | native | ✅ pass | 28210 |  |
| `heal.set_category.C` | native | ✅ pass | 22921 |  |
| `heal.search_clients.C` | native | ✅ pass | 28129 |  |
| `heal.sort_by_amount.C` | native | ❌ fail | 26951 | {'path': 'table.sort', 'equals': 'amount:asc'} → actual None replay failed: step 1 (Click Filings): postcondition failed: no matching element (skill replay: no escalation until self-healing) |
| `heal.sync_off.C` | native | ✅ pass | 70017 |  |
| `heal.autosave_on.C` | native | ✅ pass | 16803 |  |
| `heal.export.C` | native | ❌ fail | 21174 | {'path': 'menus.last', 'equals': 'export'} → actual None replay paused: step 2 (and export): interrupted |
| `heal.flag_context.C` | native | ✅ pass | 36494 |  |
| `heal.note.C` | native | ✅ pass | 45058 |  |
