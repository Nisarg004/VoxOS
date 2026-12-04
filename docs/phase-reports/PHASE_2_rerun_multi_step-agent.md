# Eval report: `multi_step` · executor `agent`

- **suite:** multi_step
- **executor:** agent
- **finished_at:** 2026-12-04T05:07:18+00:00
- **git:** d468455-dirty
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
| cost_usd | 0.28 |
| judged | 13 |
| passed | 13 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 57.28 | 67.24 | 13 |
| plan | 3260 | 4859 | 30 |
| selector | 82.28 | 90.59 | 35 |
| step_perceive | 172.6 | 297.7 | 35 |
| step_act | 3.064 | 147.1 | 36 |
| step_verify | 223.5 | 457.5 | 37 |
| step_step | 724 | 1067 | 37 |
| second_opinion | 1555 | 2177 | 20 |
| done_gate | 194.9 | 343.9 | 13 |
| case_wall | 1.32e+04 | 2.454e+04 | 13 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 1 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav_search.A` | native | ✅ pass | 9412 |  |
| `native.nav_sort.A` | native | ✅ pass | 24542 |  |
| `native.settings_two_toggles.A` | native | ✅ pass | 11564 |  |
| `native.form_fill_save.A` | native | ✅ pass | 63232 |  |
| `native.nav_note.A` | native | ✅ pass | 17042 |  |
| `native.nav_select_client.A` | native | ✅ pass | 11180 |  |
| `native.sort_desc_open_first.A` | native | ✅ pass | 24436 |  |
| `native.hinglish_settings.A` | native | ✅ pass | 14392 |  |
| `native.count_then_form.A` | native | ✅ pass | 11485 |  |
| `native.alert_then_sheet.A` | native | ✅ pass | 17275 |  |
| `native.slow_twice.A` | native | ✅ pass | 18564 |  |
| `native.export_then_reviewed.A` | native | ✅ pass | 13201 |  |
| `native.hindi_name_email.A` | native | ✅ pass | 8482 |  |
