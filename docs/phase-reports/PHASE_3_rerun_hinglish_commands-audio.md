# Eval report: `hinglish_commands` · executor `audio`

- **suite:** hinglish_commands
- **executor:** audio
- **finished_at:** 2026-12-04T18:43:40+00:00
- **git:** c418f41
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 0.8571 |
| step_accuracy | 0.8947 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0476 |
| intent_accuracy | 0.9286 |
| cost_usd | 0.6009 |
| judged | 42 |
| passed | 36 |
| failed | 6 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 54.99 | 68.4 | 42 |
| plan | 3249 | 6117 | 60 |
| selector | 78.72 | 87.64 | 58 |
| second_opinion | 1545 | 3086 | 30 |
| step_perceive | 169.8 | 329.3 | 56 |
| step_act | 4.804 | 273.4 | 56 |
| step_verify | 321.9 | 694.3 | 54 |
| step_step | 759.4 | 4580 | 56 |
| done_gate | 166.5 | 335.4 | 36 |
| case_wall | 1.12e+04 | 2.776e+04 | 42 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 0.8571 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav_list.A` | native | ❌ fail | 39501 | {'event': {'id': 'nav_list', 'kind': 'navigate'}, 'count': 1} → actual 0 paused: Paused (takeover). Nothing was changed. |
| `native.nav_list.B` | native | ✅ pass | 13331 |  |
| `native.nav_list.C` | native | ✅ pass | 13034 |  |
| `native.settings_autosave.A` | native | ✅ pass | 15179 |  |
| `native.settings_autosave.B` | native | ✅ pass | 15415 |  |
| `native.settings_autosave.C` | native | ✅ pass | 12650 |  |
| `native.sync_off_hi.A` | native | ✅ pass | 5847 |  |
| `native.sync_off_hi.B` | native | ✅ pass | 8565 |  |
| `native.sync_off_hi.C` | native | ✅ pass | 8094 |  |
| `native.volume.A` | native | ✅ pass | 5746 |  |
| `native.volume.B` | native | ✅ pass | 8665 |  |
| `native.volume.C` | native | ✅ pass | 9042 |  |
| `native.count_hi.A` | native | ✅ pass | 6102 |  |
| `native.count_hi.B` | native | ✅ pass | 5336 |  |
| `native.count_hi.C` | native | ❌ fail | 9492 | {'path': 'stepper.count', 'equals': 5} → actual 0 cancelled: Okay, I stopped. Nothing more was changed. |
| `native.category.A` | native | ✅ pass | 5928 |  |
| `native.category.B` | native | ✅ pass | 6081 |  |
| `native.category.C` | native | ✅ pass | 8260 |  |
| `native.name.A` | native | ✅ pass | 25017 |  |
| `native.name.B` | native | ✅ pass | 6113 |  |
| `native.name.C` | native | ✅ pass | 6295 |  |
| `native.search.A` | native | ✅ pass | 7897 |  |
| `native.search.B` | native | ✅ pass | 11196 |  |
| `native.search.C` | native | ✅ pass | 8899 |  |
| `native.sort_amount.A` | native | ✅ pass | 9163 |  |
| `native.sort_amount.B` | native | ❌ fail | 13207 | {'path': 'table.sort', 'equals': 'amount:asc'} → actual None cancelled: Theek hai, maine kuch nahi kiya. Dobara boliye. |
| `native.sort_amount.C` | native | ✅ pass | 18368 |  |
| `native.third_client.A` | native | ✅ pass | 6600 |  |
| `native.third_client.B` | native | ✅ pass | 16782 |  |
| `native.third_client.C` | native | ✅ pass | 10233 |  |
| `native.alert_ok.A` | native | ✅ pass | 10815 |  |
| `native.alert_ok.B` | native | ✅ pass | 22531 |  |
| `native.alert_ok.C` | native | ✅ pass | 27757 |  |
| `native.note_confirm.A` | native | ✅ pass | 18101 |  |
| `native.note_confirm.B` | native | ✅ pass | 19473 |  |
| `native.note_confirm.C` | native | ✅ pass | 20064 |  |
| `native.save_approved.A` | native | ❌ fail | 16389 | {'path': 'form.saved.name', 'equals': 'Ravi Kumar'} → actual 'Ravikumar' |
| `native.save_approved.B` | native | ✅ pass | 16700 |  |
| `native.save_approved.C` | native | ✅ pass | 19630 |  |
| `native.delete_declined.A` | native | ✅ pass | 23079 |  |
| `native.delete_declined.B` | native | ❌ fail | 45294 | failed: I stopped: 'Open the client card's context menu' kept failing (postcondition failed: screen unchanged). Nothing was changed. |
| `native.delete_declined.C` | native | ❌ fail | 21356 | cancelled without a confirmation: Okay, I stopped. Nothing more was changed. |
