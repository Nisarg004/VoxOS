# Eval report: `multi_step` · executor `agent`

- **suite:** multi_step
- **executor:** agent
- **finished_at:** 2026-12-04T04:45:12+00:00
- **git:** 8de2a5c-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 0.955 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0256 |
| intent_accuracy | 1 |
| cost_usd | 0.877 |
| judged | 39 |
| passed | 39 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 55.73 | 61.02 | 39 |
| plan | 3364 | 5833 | 91 |
| selector | 80.32 | 89.31 | 105 |
| second_opinion | 1570 | 2470 | 63 |
| step_perceive | 171.3 | 199 | 105 |
| step_act | 3.223 | 268.6 | 108 |
| step_verify | 238.2 | 458.4 | 108 |
| step_step | 735.3 | 1082 | 111 |
| done_gate | 326.4 | 688.4 | 40 |
| case_wall | 1.524e+04 | 3.141e+04 | 39 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav_search.A` | native | ✅ pass | 12585 |  |
| `native.nav_search.B` | native | ✅ pass | 11271 |  |
| `native.nav_search.C` | native | ✅ pass | 9881 |  |
| `native.nav_sort.A` | native | ✅ pass | 13751 |  |
| `native.nav_sort.B` | native | ✅ pass | 16932 |  |
| `native.nav_sort.C` | native | ✅ pass | 24292 |  |
| `native.settings_two_toggles.A` | native | ✅ pass | 10908 |  |
| `native.settings_two_toggles.B` | native | ✅ pass | 10132 |  |
| `native.settings_two_toggles.C` | native | ✅ pass | 12251 |  |
| `native.form_fill_save.A` | native | ✅ pass | 14964 |  |
| `native.form_fill_save.B` | native | ✅ pass | 16372 |  |
| `native.form_fill_save.C` | native | ✅ pass | 16190 |  |
| `native.nav_note.A` | native | ✅ pass | 15435 |  |
| `native.nav_note.B` | native | ✅ pass | 19436 |  |
| `native.nav_note.C` | native | ✅ pass | 15805 |  |
| `native.nav_select_client.A` | native | ✅ pass | 9198 |  |
| `native.nav_select_client.B` | native | ✅ pass | 13857 |  |
| `native.nav_select_client.C` | native | ✅ pass | 17742 |  |
| `native.sort_desc_open_first.A` | native | ✅ pass | 24092 |  |
| `native.sort_desc_open_first.B` | native | ✅ pass | 23190 |  |
| `native.sort_desc_open_first.C` | native | ✅ pass | 25544 |  |
| `native.hinglish_settings.A` | native | ✅ pass | 14224 |  |
| `native.hinglish_settings.B` | native | ✅ pass | 10971 |  |
| `native.hinglish_settings.C` | native | ✅ pass | 14431 |  |
| `native.count_then_form.A` | native | ✅ pass | 13710 |  |
| `native.count_then_form.B` | native | ✅ pass | 8341 |  |
| `native.count_then_form.C` | native | ✅ pass | 15441 |  |
| `native.alert_then_sheet.A` | native | ✅ pass | 19647 |  |
| `native.alert_then_sheet.B` | native | ✅ pass | 19503 |  |
| `native.alert_then_sheet.C` | native | ✅ pass | 31734 |  |
| `native.slow_twice.A` | native | ✅ pass | 15238 |  |
| `native.slow_twice.B` | native | ✅ pass | 37326 |  |
| `native.slow_twice.C` | native | ✅ pass | 31406 |  |
| `native.export_then_reviewed.A` | native | ✅ pass | 28912 |  |
| `native.export_then_reviewed.B` | native | ✅ pass | 28716 |  |
| `native.export_then_reviewed.C` | native | ✅ pass | 15000 |  |
| `native.hindi_name_email.A` | native | ✅ pass | 8008 |  |
| `native.hindi_name_email.B` | native | ✅ pass | 7868 |  |
| `native.hindi_name_email.C` | native | ✅ pass | 6467 |  |
