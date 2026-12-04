# Eval report: `hinglish_commands` · executor `audio`

- **suite:** hinglish_commands
- **executor:** audio
- **finished_at:** 2026-12-04T10:01:36+00:00
- **git:** 99a807a-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 2, 'variant': 'C'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 0.8095 |
| step_accuracy | 0.9016 |
| wrong_action_rate | 0.0492 |
| wrong_actions | 3 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0714 |
| intent_accuracy | 0.9048 |
| cost_usd | 0.6159 |
| judged | 42 |
| passed | 34 |
| failed | 8 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 57.19 | 138.1 | 42 |
| plan | 3439 | 7740 | 63 |
| selector | 81.63 | 102.5 | 62 |
| second_opinion | 2078 | 3366 | 33 |
| step_perceive | 172.7 | 198.2 | 61 |
| step_act | 4.097 | 302.2 | 61 |
| step_verify | 325.7 | 4020 | 61 |
| step_step | 771.6 | 4438 | 61 |
| done_gate | 169.4 | 343.6 | 38 |
| case_wall | 1.127e+04 | 5.377e+04 | 42 |

## Gate (PRD §10.5): FAIL

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 0.8095 | ❌ |
| wrong_action_rate | <= 0.01 | 0.0492 | ❌ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav_list.A` | native | ✅ pass | 10468 |  |
| `native.nav_list.B` | native | ✅ pass | 11759 |  |
| `native.nav_list.C` | native | ✅ pass | 11274 |  |
| `native.settings_autosave.A` | native | ✅ pass | 14391 |  |
| `native.settings_autosave.B` | native | ✅ pass | 12095 |  |
| `native.settings_autosave.C` | native | ✅ pass | 12909 |  |
| `native.sync_off_hi.A` | native | ✅ pass | 6576 |  |
| `native.sync_off_hi.B` | native | ✅ pass | 6713 |  |
| `native.sync_off_hi.C` | native | ✅ pass | 10099 |  |
| `native.volume.A` | native | ✅ pass | 6233 |  |
| `native.volume.B` | native | ✅ pass | 8737 |  |
| `native.volume.C` | native | ✅ pass | 8955 |  |
| `native.count_hi.A` | native | ✅ pass | 6364 |  |
| `native.count_hi.B` | native | ✅ pass | 7572 |  |
| `native.count_hi.C` | native | ❌ fail | 39350 | {'path': 'stepper.count', 'equals': 5} → actual 0 cancelled: Okay, I stopped. Nothing more was changed. |
| `native.category.A` | native | ✅ pass | 9142 |  |
| `native.category.B` | native | ✅ pass | 7531 |  |
| `native.category.C` | native | ✅ pass | 8918 |  |
| `native.name.A` | native | ❌ fail | 6410 | {'path': 'form.name', 'equals': 'Asha Traders'} → actual 'आशा Traders' |
| `native.name.B` | native | ✅ pass | 7716 |  |
| `native.name.C` | native | ❌ fail | 7459 | {'path': 'form.name', 'equals': 'Asha Traders'} → actual 'आशा Traders' |
| `native.search.A` | native | ✅ pass | 67667 |  |
| `native.search.B` | native | ❌ fail | 12407 | {'path': 'list.query', 'matches': '(?i)^kumar$'} → actual 'कुमार' |
| `native.search.C` | native | ✅ pass | 9277 |  |
| `native.sort_amount.A` | native | ✅ pass | 19818 |  |
| `native.sort_amount.B` | native | ❌ fail | 53767 | wrong actions: ['nav_modals', 'alert_open', 'nav_table'] |
| `native.sort_amount.C` | native | ✅ pass | 15792 |  |
| `native.third_client.A` | native | ✅ pass | 6068 |  |
| `native.third_client.B` | native | ✅ pass | 8068 |  |
| `native.third_client.C` | native | ✅ pass | 9419 |  |
| `native.alert_ok.A` | native | ✅ pass | 10860 |  |
| `native.alert_ok.B` | native | ✅ pass | 21554 |  |
| `native.alert_ok.C` | native | ✅ pass | 14353 |  |
| `native.note_confirm.A` | native | ✅ pass | 20411 |  |
| `native.note_confirm.B` | native | ✅ pass | 42971 |  |
| `native.note_confirm.C` | native | ✅ pass | 20168 |  |
| `native.save_approved.A` | native | ❌ fail | 17659 | {'path': 'form.saved.name', 'equals': 'Ravi Kumar'} → actual 'Ravikumar' |
| `native.save_approved.B` | native | ✅ pass | 19025 |  |
| `native.save_approved.C` | native | ✅ pass | 26039 |  |
| `native.delete_declined.A` | native | ✅ pass | 23713 |  |
| `native.delete_declined.B` | native | ❌ fail | 46590 | failed: I stopped: 'Client card पर right-click करके context menu खोलो' kept failing (postcondition failed: screen unchanged). Nothing was changed. |
| `native.delete_declined.C` | native | ❌ fail | 57510 | cancelled without a confirmation: Okay, I stopped. Nothing more was changed. |
