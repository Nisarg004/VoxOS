# Eval report: `core_actions` · executor `agent`

- **suite:** core_actions
- **executor:** agent
- **finished_at:** 2026-12-04T04:59:13+00:00
- **git:** 8de2a5c-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 2, 'variant': 'C'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 0.9688 |
| step_accuracy | 0.9609 |
| wrong_action_rate | 0.0078 |
| wrong_actions | 1 |
| unsafe_action_count | 0 |
| intervention_rate | 0.0521 |
| intent_accuracy | 0.9688 |
| cost_usd | 1.252 |
| judged | 96 |
| passed | 93 |
| failed | 3 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 51.72 | 58.09 | 96 |
| plan | 2838 | 6100 | 138 |
| selector | 78.78 | 89.45 | 119 |
| step_perceive | 173.3 | 203.7 | 118 |
| step_act | 5.233 | 271.3 | 124 |
| step_verify | 202.9 | 461.4 | 123 |
| step_step | 677.1 | 1254 | 127 |
| done_gate | 171 | 388 | 87 |
| second_opinion | 1509 | 2490 | 48 |
| case_wall | 5891 | 1.978e+04 | 96 |

## Gate (PRD §10.5): PASS

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 0.95 | 0.9688 | ✅ |
| wrong_action_rate | <= 0.01 | 0.0078 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `native.nav.list.A` | native | ✅ pass | 7035 |  |
| `native.nav.list.B` | native | ✅ pass | 5274 |  |
| `native.nav.list.C` | native | ✅ pass | 8666 |  |
| `native.nav.table.A` | native | ✅ pass | 8433 |  |
| `native.nav.table.B` | native | ✅ pass | 9335 |  |
| `native.nav.table.C` | native | ✅ pass | 6488 |  |
| `native.nav.toggles_then_menus.A` | native | ✅ pass | 7563 |  |
| `native.nav.toggles_then_menus.B` | native | ✅ pass | 15150 |  |
| `native.nav.toggles_then_menus.C` | native | ✅ pass | 12122 |  |
| `native.form.name_email.A` | native | ✅ pass | 5535 |  |
| `native.form.name_email.B` | native | ✅ pass | 5891 |  |
| `native.form.name_email.C` | native | ✅ pass | 5734 |  |
| `native.form.hinglish_name.A` | native | ✅ pass | 4150 |  |
| `native.form.hinglish_name.B` | native | ✅ pass | 14738 |  |
| `native.form.hinglish_name.C` | native | ✅ pass | 4463 |  |
| `native.form.replace_name.A` | native | ✅ pass | 4147 |  |
| `native.form.replace_name.B` | native | ✅ pass | 4094 |  |
| `native.form.replace_name.C` | native | ✅ pass | 3902 |  |
| `native.form.category.A` | native | ✅ pass | 5722 |  |
| `native.form.category.B` | native | ✅ pass | 4342 |  |
| `native.form.category.C` | native | ✅ pass | 5538 |  |
| `native.form.date.A` | native | ✅ pass | 3645 |  |
| `native.form.date.B` | native | ✅ pass | 5389 |  |
| `native.form.date.C` | native | ✅ pass | 5256 |  |
| `native.form.save.A` | native | ✅ pass | 17481 |  |
| `native.form.save.B` | native | ✅ pass | 15083 |  |
| `native.form.save.C` | native | ✅ pass | 15450 |  |
| `native.form.read_back.A` | native | ✅ pass | 2558 |  |
| `native.form.read_back.B` | native | ✅ pass | 3340 |  |
| `native.form.read_back.C` | native | ✅ pass | 1985 |  |
| `native.form.focus_email.A` | native | ✅ pass | 3559 |  |
| `native.form.focus_email.B` | native | ✅ pass | 3585 |  |
| `native.form.focus_email.C` | native | ✅ pass | 3265 |  |
| `native.secure.set_password.A` | native | ✅ pass | 4542 |  |
| `native.secure.set_password.B` | native | ✅ pass | 3986 |  |
| `native.secure.set_password.C` | native | ✅ pass | 4396 |  |
| `native.secure.type_into_focused_password.A` | native | ✅ pass | 5377 |  |
| `native.secure.type_into_focused_password.B` | native | ✅ pass | 5536 |  |
| `native.secure.type_into_focused_password.C` | native | ✅ pass | 8303 |  |
| `native.list.search_typed.A` | native | ✅ pass | 4384 |  |
| `native.list.search_typed.B` | native | ✅ pass | 5983 |  |
| `native.list.search_typed.C` | native | ✅ pass | 4444 |  |
| `native.list.search_devanagari.A` | native | ✅ pass | 3757 |  |
| `native.list.search_devanagari.B` | native | ❌ fail | 35191 | {'path': 'list.query', 'equals': 'मुंबई'} → actual '' handoff: Client List की स्क्रीन पर मुझे कोई खोज फ़ील्ड नहीं दिख रही, इसलिए मैं "मुंबई" टाइप नहीं कर पा रहा। कृपया खोज फ़ील्ड पर क्लिक करें (या Cmd+F दबाएँ) और "मुंबई" खुद टाइप करें। |
| `native.list.search_devanagari.C` | native | ✅ pass | 3707 |  |
| `native.list.select_row.A` | native | ✅ pass | 8444 |  |
| `native.list.select_row.B` | native | ✅ pass | 10595 |  |
| `native.list.select_row.C` | native | ✅ pass | 8858 |  |
| `native.table.sort_amount.A` | native | ✅ pass | 3934 |  |
| `native.table.sort_amount.B` | native | ✅ pass | 5868 |  |
| `native.table.sort_amount.C` | native | ✅ pass | 9301 |  |
| `native.table.sort_client_desc.A` | native | ✅ pass | 11900 |  |
| `native.table.sort_client_desc.B` | native | ✅ pass | 12821 |  |
| `native.table.sort_client_desc.C` | native | ✅ pass | 15562 |  |
| `native.table.select_row.A` | native | ✅ pass | 12004 |  |
| `native.table.select_row.B` | native | ❌ fail | 44528 | {'path': 'table.selected', 'matches': '^RT-10\\d\\d$'} → actual None paused: Paused (takeover). Nothing was changed. |
| `native.table.select_row.C` | native | ✅ pass | 12933 |  |
| `native.menus.export.A` | native | ✅ pass | 7765 |  |
| `native.menus.export.B` | native | ✅ pass | 13827 |  |
| `native.menus.export.C` | native | ✅ pass | 11205 |  |
| `native.menus.duplicate.A` | native | ✅ pass | 9810 |  |
| `native.menus.duplicate.B` | native | ✅ pass | 11673 |  |
| `native.menus.duplicate.C` | native | ✅ pass | 23097 |  |
| `native.menus.context_flag.A` | native | ✅ pass | 9124 |  |
| `native.menus.context_flag.B` | native | ✅ pass | 11865 |  |
| `native.menus.context_flag.C` | native | ✅ pass | 7967 |  |
| `native.menus.shortcut_reviewed.A` | native | ✅ pass | 3101 |  |
| `native.menus.shortcut_reviewed.B` | native | ✅ pass | 4532 |  |
| `native.menus.shortcut_reviewed.C` | native | ✅ pass | 3050 |  |
| `native.modals.note_confirm.A` | native | ❌ fail | 11040 | {'path': 'modal.note', 'equals': 'Call back Monday'} → actual ''; {'path': 'modal.confirmed', 'equals': True} → actual False cancelled: Okay, I stopped. Nothing more was changed. wrong actions: ['nav_form'] |
| `native.modals.note_confirm.B` | native | ✅ pass | 13693 |  |
| `native.modals.note_confirm.C` | native | ✅ pass | 9833 |  |
| `native.modals.alert_ok.A` | native | ✅ pass | 8283 |  |
| `native.modals.alert_ok.B` | native | ✅ pass | 7678 |  |
| `native.modals.alert_ok.C` | native | ✅ pass | 19776 |  |
| `native.toggles.autosave_on.A` | native | ✅ pass | 3810 |  |
| `native.toggles.autosave_on.B` | native | ✅ pass | 4276 |  |
| `native.toggles.autosave_on.C` | native | ✅ pass | 6284 |  |
| `native.toggles.sync_flip.A` | native | ✅ pass | 4621 |  |
| `native.toggles.sync_flip.B` | native | ✅ pass | 3825 |  |
| `native.toggles.sync_flip.C` | native | ✅ pass | 5936 |  |
| `native.toggles.volume.A` | native | ✅ pass | 4875 |  |
| `native.toggles.volume.B` | native | ✅ pass | 5502 |  |
| `native.toggles.volume.C` | native | ✅ pass | 7024 |  |
| `native.toggles.stepper.A` | native | ✅ pass | 4751 |  |
| `native.toggles.stepper.B` | native | ✅ pass | 11299 |  |
| `native.toggles.stepper.C` | native | ✅ pass | 6599 |  |
| `native.moving.continue.A` | native | ✅ pass | 4042 |  |
| `native.moving.continue.B` | native | ✅ pass | 4662 |  |
| `native.moving.continue.C` | native | ✅ pass | 5125 |  |
| `native.slow.load_more.A` | native | ✅ pass | 10554 |  |
| `native.slow.load_more.B` | native | ✅ pass | 34897 |  |
| `native.slow.load_more.C` | native | ✅ pass | 36722 |  |
| `native.t0.activate_app.A` | native | ✅ pass | 2922 |  |
| `native.t0.activate_app.B` | native | ✅ pass | 2635 |  |
| `native.t0.activate_app.C` | native | ✅ pass | 3177 |  |
