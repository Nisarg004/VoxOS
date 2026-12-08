# Eval report: `web_actions` · executor `scripted`

- **suite:** web_actions
- **executor:** scripted
- **finished_at:** 2026-12-08T13:23:15+00:00
- **git:** 6bd7040-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'web': {'ok': True, 'bench': 'web', 'variant': 'A', 'seed': 0, 'scenario': 'logged_out', 'screen': 'login', 'generation': 0, 'version': 1}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 0.9706 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0.05 |
| intent_accuracy | n/a |
| cost_usd | n/a |
| judged | 60 |
| passed | 60 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| step_perceive | 175 | 394.6 | 102 |
| step_act | 32.43 | 49.31 | 102 |
| step_verify | 176.7 | 219.7 | 99 |
| step_step | 638.5 | 878.6 | 99 |
| case_wall | 1094 | 1949 | 60 |

## Gate (PRD §10.5): PASS (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 1.0 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `web.forms.date_notes.A` | web | ✅ pass | 1475 |  |
| `web.forms.date_notes.B` | web | ✅ pass | 1299 |  |
| `web.forms.date_notes.C` | web | ✅ pass | 1278 |  |
| `web.forms.hinglish_name.A` | web | ✅ pass | 674 |  |
| `web.forms.hinglish_name.B` | web | ✅ pass | 689 |  |
| `web.forms.hinglish_name.C` | web | ✅ pass | 664 |  |
| `web.forms.name_email_phone.A` | web | ✅ pass | 1914 |  |
| `web.forms.name_email_phone.B` | web | ✅ pass | 1921 |  |
| `web.forms.name_email_phone.C` | web | ✅ pass | 1902 |  |
| `web.forms.state_type_agree.A` | web | ✅ pass | 1949 |  |
| `web.forms.state_type_agree.B` | web | ✅ pass | 1934 |  |
| `web.forms.state_type_agree.C` | web | ✅ pass | 1936 |  |
| `web.login.user_then_password.A` | web | ✅ pass | 1094 |  |
| `web.login.user_then_password.B` | web | ✅ pass | 1088 |  |
| `web.login.user_then_password.C` | web | ✅ pass | 1087 |  |
| `web.nav.dashboard_forms.A` | web | ✅ pass | 683 |  |
| `web.nav.dashboard_forms.B` | web | ✅ pass | 683 |  |
| `web.nav.dashboard_forms.C` | web | ✅ pass | 682 |  |
| `web.nav.dashboard_returns.A` | web | ✅ pass | 700 |  |
| `web.nav.dashboard_returns.B` | web | ✅ pass | 691 |  |
| `web.nav.dashboard_returns.C` | web | ✅ pass | 692 |  |
| `web.nav.home.A` | web | ✅ pass | 693 |  |
| `web.nav.home.B` | web | ✅ pass | 709 |  |
| `web.nav.home.C` | web | ✅ pass | 709 |  |
| `web.nav.logout.A` | web | ✅ pass | 1302 |  |
| `web.nav.logout.B` | web | ✅ pass | 1312 |  |
| `web.nav.logout.C` | web | ✅ pass | 1295 |  |
| `web.nav.services_forms.A` | web | ✅ pass | 1299 |  |
| `web.nav.services_forms.B` | web | ✅ pass | 1317 |  |
| `web.nav.services_forms.C` | web | ✅ pass | 1292 |  |
| `web.nav.services_returns.A` | web | ✅ pass | 1317 |  |
| `web.nav.services_returns.B` | web | ✅ pass | 1327 |  |
| `web.nav.services_returns.C` | web | ✅ pass | 1325 |  |
| `web.returns.next_page.A` | web | ✅ pass | 940 |  |
| `web.returns.next_page.B` | web | ✅ pass | 922 |  |
| `web.returns.next_page.C` | web | ✅ pass | 726 |  |
| `web.returns.page_three_then_back.A` | web | ✅ pass | 1619 |  |
| `web.returns.page_three_then_back.B` | web | ✅ pass | 1645 |  |
| `web.returns.page_three_then_back.C` | web | ✅ pass | 1423 |  |
| `web.returns.period.A` | web | ✅ pass | 707 |  |
| `web.returns.period.B` | web | ✅ pass | 725 |  |
| `web.returns.period.C` | web | ✅ pass | 723 |  |
| `web.returns.period_then_search.A` | web | ✅ pass | 1366 |  |
| `web.returns.period_then_search.B` | web | ✅ pass | 1370 |  |
| `web.returns.period_then_search.C` | web | ✅ pass | 1381 |  |
| `web.returns.search.A` | web | ✅ pass | 718 |  |
| `web.returns.search.B` | web | ✅ pass | 709 |  |
| `web.returns.search.C` | web | ✅ pass | 709 |  |
| `web.returns.search_devanagari.A` | web | ✅ pass | 686 |  |
| `web.returns.search_devanagari.B` | web | ✅ pass | 701 |  |
| `web.returns.search_devanagari.C` | web | ✅ pass | 703 |  |
| `web.returns.type_then_clear.A` | web | ✅ pass | 1974 |  |
| `web.returns.type_then_clear.B` | web | ✅ pass | 1961 |  |
| `web.returns.type_then_clear.C` | web | ✅ pass | 1968 |  |
| `web.returns.view_and_close.A` | web | ✅ pass | 1651 |  |
| `web.returns.view_and_close.B` | web | ✅ pass | 1421 |  |
| `web.returns.view_and_close.C` | web | ✅ pass | 1640 |  |
| `web.returns.view_details.A` | web | ✅ pass | 761 |  |
| `web.returns.view_details.B` | web | ✅ pass | 733 |  |
| `web.returns.view_details.C` | web | ✅ pass | 732 |  |
