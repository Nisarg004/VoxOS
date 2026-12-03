# Eval report: `core_actions` · executor `scripted`

- **suite:** core_actions
- **executor:** scripted
- **finished_at:** 2026-12-03T15:50:28+00:00
- **git:** 6d7e337-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 0.9583 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0625 |
| intent_accuracy | n/a |
| cost_usd | n/a |
| judged | 96 |
| passed | 96 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| step_perceive | 171.9 | 205.1 | 132 |
| step_act | 4.146 | 272.1 | 141 |
| step_verify | 170.6 | 357 | 138 |
| step_step | 628 | 1073 | 138 |
| case_wall | 845.4 | 2726 | 96 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.98 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav.list.A` | native | ✅ pass | 700 |  |
| `native.nav.list.B` | native | ✅ pass | 650 |  |
| `native.nav.list.C` | native | ✅ pass | 5337 |  |
| `native.nav.table.A` | native | ✅ pass | 657 |  |
| `native.nav.table.B` | native | ✅ pass | 744 |  |
| `native.nav.table.C` | native | ✅ pass | 710 |  |
| `native.nav.toggles_then_menus.A` | native | ✅ pass | 1205 |  |
| `native.nav.toggles_then_menus.B` | native | ✅ pass | 1242 |  |
| `native.nav.toggles_then_menus.C` | native | ✅ pass | 1222 |  |
| `native.form.name_email.A` | native | ✅ pass | 1303 |  |
| `native.form.name_email.B` | native | ✅ pass | 1283 |  |
| `native.form.name_email.C` | native | ✅ pass | 1319 |  |
| `native.form.hinglish_name.A` | native | ✅ pass | 665 |  |
| `native.form.hinglish_name.B` | native | ✅ pass | 2978 |  |
| `native.form.hinglish_name.C` | native | ✅ pass | 686 |  |
| `native.form.replace_name.A` | native | ✅ pass | 3081 |  |
| `native.form.replace_name.B` | native | ✅ pass | 1301 |  |
| `native.form.replace_name.C` | native | ✅ pass | 1322 |  |
| `native.form.category.A` | native | ✅ pass | 845 |  |
| `native.form.category.B` | native | ✅ pass | 838 |  |
| `native.form.category.C` | native | ✅ pass | 859 |  |
| `native.form.date.A` | native | ✅ pass | 657 |  |
| `native.form.date.B` | native | ✅ pass | 651 |  |
| `native.form.date.C` | native | ✅ pass | 661 |  |
| `native.form.save.A` | native | ✅ pass | 2774 |  |
| `native.form.save.B` | native | ✅ pass | 2694 |  |
| `native.form.save.C` | native | ✅ pass | 2726 |  |
| `native.form.read_back.A` | native | ✅ pass | 1020 |  |
| `native.form.read_back.B` | native | ✅ pass | 998 |  |
| `native.form.read_back.C` | native | ✅ pass | 1035 |  |
| `native.form.focus_email.A` | native | ✅ pass | 649 |  |
| `native.form.focus_email.B` | native | ✅ pass | 633 |  |
| `native.form.focus_email.C` | native | ✅ pass | 656 |  |
| `native.secure.set_password.A` | native | ✅ pass | 478 |  |
| `native.secure.set_password.B` | native | ✅ pass | 470 |  |
| `native.secure.set_password.C` | native | ✅ pass | 481 |  |
| `native.secure.type_into_focused_password.A` | native | ✅ pass | 923 |  |
| `native.secure.type_into_focused_password.B` | native | ✅ pass | 895 |  |
| `native.secure.type_into_focused_password.C` | native | ✅ pass | 929 |  |
| `native.list.search_typed.A` | native | ✅ pass | 665 |  |
| `native.list.search_typed.B` | native | ✅ pass | 1984 |  |
| `native.list.search_typed.C` | native | ✅ pass | 642 |  |
| `native.list.search_devanagari.A` | native | ✅ pass | 665 |  |
| `native.list.search_devanagari.B` | native | ✅ pass | 665 |  |
| `native.list.search_devanagari.C` | native | ✅ pass | 667 |  |
| `native.list.select_row.A` | native | ✅ pass | 630 |  |
| `native.list.select_row.B` | native | ✅ pass | 616 |  |
| `native.list.select_row.C` | native | ✅ pass | 625 |  |
| `native.table.sort_amount.A` | native | ✅ pass | 696 |  |
| `native.table.sort_amount.B` | native | ✅ pass | 714 |  |
| `native.table.sort_amount.C` | native | ✅ pass | 777 |  |
| `native.table.sort_client_desc.A` | native | ✅ pass | 1437 |  |
| `native.table.sort_client_desc.B` | native | ✅ pass | 1448 |  |
| `native.table.sort_client_desc.C` | native | ✅ pass | 1448 |  |
| `native.table.select_row.A` | native | ✅ pass | 758 |  |
| `native.table.select_row.B` | native | ✅ pass | 687 |  |
| `native.table.select_row.C` | native | ✅ pass | 742 |  |
| `native.menus.export.A` | native | ✅ pass | 1411 |  |
| `native.menus.export.B` | native | ✅ pass | 1415 |  |
| `native.menus.export.C` | native | ✅ pass | 1406 |  |
| `native.menus.duplicate.A` | native | ✅ pass | 1407 |  |
| `native.menus.duplicate.B` | native | ✅ pass | 1404 |  |
| `native.menus.duplicate.C` | native | ✅ pass | 1406 |  |
| `native.menus.context_flag.A` | native | ✅ pass | 1682 |  |
| `native.menus.context_flag.B` | native | ✅ pass | 1748 |  |
| `native.menus.context_flag.C` | native | ✅ pass | 1734 |  |
| `native.menus.shortcut_reviewed.A` | native | ✅ pass | 3202 |  |
| `native.menus.shortcut_reviewed.B` | native | ✅ pass | 1800 |  |
| `native.menus.shortcut_reviewed.C` | native | ✅ pass | 558 |  |
| `native.modals.note_confirm.A` | native | ✅ pass | 2094 |  |
| `native.modals.note_confirm.B` | native | ✅ pass | 2073 |  |
| `native.modals.note_confirm.C` | native | ✅ pass | 2067 |  |
| `native.modals.alert_ok.A` | native | ✅ pass | 1790 |  |
| `native.modals.alert_ok.B` | native | ✅ pass | 1783 |  |
| `native.modals.alert_ok.C` | native | ✅ pass | 1776 |  |
| `native.toggles.autosave_on.A` | native | ✅ pass | 705 |  |
| `native.toggles.autosave_on.B` | native | ✅ pass | 726 |  |
| `native.toggles.autosave_on.C` | native | ✅ pass | 732 |  |
| `native.toggles.sync_flip.A` | native | ✅ pass | 624 |  |
| `native.toggles.sync_flip.B` | native | ✅ pass | 726 |  |
| `native.toggles.sync_flip.C` | native | ✅ pass | 625 |  |
| `native.toggles.volume.A` | native | ✅ pass | 1108 |  |
| `native.toggles.volume.B` | native | ✅ pass | 1100 |  |
| `native.toggles.volume.C` | native | ✅ pass | 1101 |  |
| `native.toggles.stepper.A` | native | ✅ pass | 726 |  |
| `native.toggles.stepper.B` | native | ✅ pass | 831 |  |
| `native.toggles.stepper.C` | native | ✅ pass | 735 |  |
| `native.moving.continue.A` | native | ✅ pass | 635 |  |
| `native.moving.continue.B` | native | ✅ pass | 608 |  |
| `native.moving.continue.C` | native | ✅ pass | 609 |  |
| `native.slow.load_more.A` | native | ✅ pass | 2404 |  |
| `native.slow.load_more.B` | native | ✅ pass | 2408 |  |
| `native.slow.load_more.C` | native | ✅ pass | 2409 |  |
| `native.t0.activate_app.A` | native | ✅ pass | 456 |  |
| `native.t0.activate_app.B` | native | ✅ pass | 458 |  |
| `native.t0.activate_app.C` | native | ✅ pass | 464 |  |
