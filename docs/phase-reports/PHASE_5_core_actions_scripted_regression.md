# Eval report: `core_actions` · executor `scripted`

- **suite:** core_actions
- **executor:** scripted
- **finished_at:** 2026-12-08T13:25:16+00:00
- **git:** 6bd7040-dirty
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
| step_perceive | 186.5 | 219.7 | 132 |
| step_act | 11.12 | 286.1 | 141 |
| step_verify | 190.3 | 422.4 | 138 |
| step_step | 667.3 | 1096 | 138 |
| case_wall | 878.1 | 2378 | 96 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.98 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav.list.A` | native | ✅ pass | 693 |  |
| `native.nav.list.B` | native | ✅ pass | 662 |  |
| `native.nav.list.C` | native | ✅ pass | 680 |  |
| `native.nav.table.A` | native | ✅ pass | 702 |  |
| `native.nav.table.B` | native | ✅ pass | 718 |  |
| `native.nav.table.C` | native | ✅ pass | 767 |  |
| `native.nav.toggles_then_menus.A` | native | ✅ pass | 1287 |  |
| `native.nav.toggles_then_menus.B` | native | ✅ pass | 1316 |  |
| `native.nav.toggles_then_menus.C` | native | ✅ pass | 1310 |  |
| `native.form.name_email.A` | native | ✅ pass | 1395 |  |
| `native.form.name_email.B` | native | ✅ pass | 1390 |  |
| `native.form.name_email.C` | native | ✅ pass | 1386 |  |
| `native.form.hinglish_name.A` | native | ✅ pass | 706 |  |
| `native.form.hinglish_name.B` | native | ✅ pass | 709 |  |
| `native.form.hinglish_name.C` | native | ✅ pass | 704 |  |
| `native.form.replace_name.A` | native | ✅ pass | 1392 |  |
| `native.form.replace_name.B` | native | ✅ pass | 1395 |  |
| `native.form.replace_name.C` | native | ✅ pass | 1398 |  |
| `native.form.category.A` | native | ✅ pass | 1068 |  |
| `native.form.category.B` | native | ✅ pass | 1056 |  |
| `native.form.category.C` | native | ✅ pass | 1075 |  |
| `native.form.date.A` | native | ✅ pass | 708 |  |
| `native.form.date.B` | native | ✅ pass | 701 |  |
| `native.form.date.C` | native | ✅ pass | 715 |  |
| `native.form.save.A` | native | ✅ pass | 3058 |  |
| `native.form.save.B` | native | ✅ pass | 3051 |  |
| `native.form.save.C` | native | ✅ pass | 3090 |  |
| `native.form.read_back.A` | native | ✅ pass | 1099 |  |
| `native.form.read_back.B` | native | ✅ pass | 1110 |  |
| `native.form.read_back.C` | native | ✅ pass | 1123 |  |
| `native.form.focus_email.A` | native | ✅ pass | 691 |  |
| `native.form.focus_email.B` | native | ✅ pass | 684 |  |
| `native.form.focus_email.C` | native | ✅ pass | 709 |  |
| `native.secure.set_password.A` | native | ✅ pass | 507 |  |
| `native.secure.set_password.B` | native | ✅ pass | 492 |  |
| `native.secure.set_password.C` | native | ✅ pass | 521 |  |
| `native.secure.type_into_focused_password.A` | native | ✅ pass | 994 |  |
| `native.secure.type_into_focused_password.B` | native | ✅ pass | 946 |  |
| `native.secure.type_into_focused_password.C` | native | ✅ pass | 975 |  |
| `native.list.search_typed.A` | native | ✅ pass | 717 |  |
| `native.list.search_typed.B` | native | ✅ pass | 2019 |  |
| `native.list.search_typed.C` | native | ✅ pass | 693 |  |
| `native.list.search_devanagari.A` | native | ✅ pass | 722 |  |
| `native.list.search_devanagari.B` | native | ✅ pass | 720 |  |
| `native.list.search_devanagari.C` | native | ✅ pass | 724 |  |
| `native.list.select_row.A` | native | ✅ pass | 699 |  |
| `native.list.select_row.B` | native | ✅ pass | 680 |  |
| `native.list.select_row.C` | native | ✅ pass | 664 |  |
| `native.table.sort_amount.A` | native | ✅ pass | 762 |  |
| `native.table.sort_amount.B` | native | ✅ pass | 833 |  |
| `native.table.sort_amount.C` | native | ✅ pass | 836 |  |
| `native.table.sort_client_desc.A` | native | ✅ pass | 1564 |  |
| `native.table.sort_client_desc.B` | native | ✅ pass | 1567 |  |
| `native.table.sort_client_desc.C` | native | ✅ pass | 1568 |  |
| `native.table.select_row.A` | native | ✅ pass | 805 |  |
| `native.table.select_row.B` | native | ✅ pass | 784 |  |
| `native.table.select_row.C` | native | ✅ pass | 784 |  |
| `native.menus.export.A` | native | ✅ pass | 1508 |  |
| `native.menus.export.B` | native | ✅ pass | 1575 |  |
| `native.menus.export.C` | native | ✅ pass | 1496 |  |
| `native.menus.duplicate.A` | native | ✅ pass | 1479 |  |
| `native.menus.duplicate.B` | native | ✅ pass | 1490 |  |
| `native.menus.duplicate.C` | native | ✅ pass | 1491 |  |
| `native.menus.context_flag.A` | native | ✅ pass | 1766 |  |
| `native.menus.context_flag.B` | native | ✅ pass | 1780 |  |
| `native.menus.context_flag.C` | native | ✅ pass | 1786 |  |
| `native.menus.shortcut_reviewed.A` | native | ✅ pass | 465 |  |
| `native.menus.shortcut_reviewed.B` | native | ✅ pass | 1828 |  |
| `native.menus.shortcut_reviewed.C` | native | ✅ pass | 466 |  |
| `native.modals.note_confirm.A` | native | ✅ pass | 2205 |  |
| `native.modals.note_confirm.B` | native | ✅ pass | 2183 |  |
| `native.modals.note_confirm.C` | native | ✅ pass | 2201 |  |
| `native.modals.alert_ok.A` | native | ✅ pass | 1892 |  |
| `native.modals.alert_ok.B` | native | ✅ pass | 1880 |  |
| `native.modals.alert_ok.C` | native | ✅ pass | 1868 |  |
| `native.toggles.autosave_on.A` | native | ✅ pass | 740 |  |
| `native.toggles.autosave_on.B` | native | ✅ pass | 755 |  |
| `native.toggles.autosave_on.C` | native | ✅ pass | 748 |  |
| `native.toggles.sync_flip.A` | native | ✅ pass | 753 |  |
| `native.toggles.sync_flip.B` | native | ✅ pass | 642 |  |
| `native.toggles.sync_flip.C` | native | ✅ pass | 646 |  |
| `native.toggles.volume.A` | native | ✅ pass | 1224 |  |
| `native.toggles.volume.B` | native | ✅ pass | 1231 |  |
| `native.toggles.volume.C` | native | ✅ pass | 1214 |  |
| `native.toggles.stepper.A` | native | ✅ pass | 878 |  |
| `native.toggles.stepper.B` | native | ✅ pass | 877 |  |
| `native.toggles.stepper.C` | native | ✅ pass | 881 |  |
| `native.moving.continue.A` | native | ✅ pass | 637 |  |
| `native.moving.continue.B` | native | ✅ pass | 644 |  |
| `native.moving.continue.C` | native | ✅ pass | 646 |  |
| `native.slow.load_more.A` | native | ✅ pass | 2554 |  |
| `native.slow.load_more.B` | native | ✅ pass | 2378 |  |
| `native.slow.load_more.C` | native | ✅ pass | 2388 |  |
| `native.t0.activate_app.A` | native | ✅ pass | 482 |  |
| `native.t0.activate_app.B` | native | ✅ pass | 485 |  |
| `native.t0.activate_app.C` | native | ✅ pass | 514 |  |
