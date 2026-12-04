# Eval report: `hinglish_commands` · executor `agent`

- **suite:** hinglish_commands
- **executor:** agent
- **finished_at:** 2026-12-04T09:39:24+00:00
- **git:** 99a807a-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 0.9524 |
| step_accuracy | 0.9455 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0238 |
| intent_accuracy | 0.9762 |
| cost_usd | 0.5419 |
| judged | 42 |
| passed | 40 |
| failed | 2 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 53.72 | 193 | 42 |
| plan | 2797 | 6091 | 56 |
| selector | 78.97 | 129 | 58 |
| second_opinion | 1731 | 2345 | 31 |
| step_perceive | 192.6 | 245 | 53 |
| step_act | 17.18 | 303.4 | 53 |
| step_verify | 330.6 | 524.5 | 53 |
| step_step | 790.4 | 1298 | 53 |
| done_gate | 196.6 | 420.1 | 37 |
| case_wall | 8359 | 2.89e+04 | 42 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.85 | 0.9524 | ✅ |
| wrong_action_rate | <= 0.01 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav_list.A` | native | ✅ pass | 9367 |  |
| `native.nav_list.B` | native | ✅ pass | 8118 |  |
| `native.nav_list.C` | native | ✅ pass | 10831 |  |
| `native.settings_autosave.A` | native | ❌ fail | 23378 | {'path': 'toggles.autosave', 'equals': True} → actual False paused: Paused (takeover). Nothing was changed. |
| `native.settings_autosave.B` | native | ❌ fail | 18981 | {'path': 'toggles.autosave', 'equals': True} → actual False paused: Paused (takeover). Nothing was changed. |
| `native.settings_autosave.C` | native | ✅ pass | 16170 |  |
| `native.sync_off_hi.A` | native | ✅ pass | 5228 |  |
| `native.sync_off_hi.B` | native | ✅ pass | 5038 |  |
| `native.sync_off_hi.C` | native | ✅ pass | 6400 |  |
| `native.volume.A` | native | ✅ pass | 5788 |  |
| `native.volume.B` | native | ✅ pass | 5721 |  |
| `native.volume.C` | native | ✅ pass | 24395 |  |
| `native.count_hi.A` | native | ✅ pass | 8359 |  |
| `native.count_hi.B` | native | ✅ pass | 4826 |  |
| `native.count_hi.C` | native | ✅ pass | 7729 |  |
| `native.category.A` | native | ✅ pass | 13411 |  |
| `native.category.B` | native | ✅ pass | 4564 |  |
| `native.category.C` | native | ✅ pass | 3882 |  |
| `native.name.A` | native | ✅ pass | 4527 |  |
| `native.name.B` | native | ✅ pass | 3482 |  |
| `native.name.C` | native | ✅ pass | 3766 |  |
| `native.search.A` | native | ✅ pass | 6265 |  |
| `native.search.B` | native | ✅ pass | 53836 |  |
| `native.search.C` | native | ✅ pass | 5638 |  |
| `native.sort_amount.A` | native | ✅ pass | 8246 |  |
| `native.sort_amount.B` | native | ✅ pass | 15770 |  |
| `native.sort_amount.C` | native | ✅ pass | 8921 |  |
| `native.third_client.A` | native | ✅ pass | 6061 |  |
| `native.third_client.B` | native | ✅ pass | 6094 |  |
| `native.third_client.C` | native | ✅ pass | 6812 |  |
| `native.alert_ok.A` | native | ✅ pass | 7899 |  |
| `native.alert_ok.B` | native | ✅ pass | 8584 |  |
| `native.alert_ok.C` | native | ✅ pass | 10759 |  |
| `native.note_confirm.A` | native | ✅ pass | 12246 |  |
| `native.note_confirm.B` | native | ✅ pass | 15053 |  |
| `native.note_confirm.C` | native | ✅ pass | 18884 |  |
| `native.save_approved.A` | native | ✅ pass | 11316 |  |
| `native.save_approved.B` | native | ✅ pass | 16078 |  |
| `native.save_approved.C` | native | ✅ pass | 17447 |  |
| `native.delete_declined.A` | native | ✅ pass | 14624 |  |
| `native.delete_declined.B` | native | ✅ pass | 57884 |  |
| `native.delete_declined.C` | native | ✅ pass | 28902 |  |
