# Eval report: `web_actions` · executor `scripted`

- **suite:** web_actions
- **executor:** scripted
- **finished_at:** 2026-12-08T06:55:53+00:00
- **git:** 0e37255-dirty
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
| step_perceive | 178.8 | 412.6 | 102 |
| step_act | 34.9 | 51.23 | 102 |
| step_verify | 179.1 | 202.6 | 99 |
| step_step | 651.3 | 883.9 | 99 |
| case_wall | 1116 | 1976 | 60 |

## Gate (PRD §10.5): PASS (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 1.0 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `web.forms.date_notes.A` | web | ✅ pass | 1444 |  |
| `web.forms.date_notes.B` | web | ✅ pass | 1295 |  |
| `web.forms.date_notes.C` | web | ✅ pass | 1300 |  |
| `web.forms.hinglish_name.A` | web | ✅ pass | 682 |  |
| `web.forms.hinglish_name.B` | web | ✅ pass | 699 |  |
| `web.forms.hinglish_name.C` | web | ✅ pass | 680 |  |
| `web.forms.name_email_phone.A` | web | ✅ pass | 1920 |  |
| `web.forms.name_email_phone.B` | web | ✅ pass | 1944 |  |
| `web.forms.name_email_phone.C` | web | ✅ pass | 1949 |  |
| `web.forms.state_type_agree.A` | web | ✅ pass | 1979 |  |
| `web.forms.state_type_agree.B` | web | ✅ pass | 1975 |  |
| `web.forms.state_type_agree.C` | web | ✅ pass | 1966 |  |
| `web.login.user_then_password.A` | web | ✅ pass | 1107 |  |
| `web.login.user_then_password.B` | web | ✅ pass | 1113 |  |
| `web.login.user_then_password.C` | web | ✅ pass | 1116 |  |
| `web.nav.dashboard_forms.A` | web | ✅ pass | 708 |  |
| `web.nav.dashboard_forms.B` | web | ✅ pass | 715 |  |
| `web.nav.dashboard_forms.C` | web | ✅ pass | 691 |  |
| `web.nav.dashboard_returns.A` | web | ✅ pass | 711 |  |
| `web.nav.dashboard_returns.B` | web | ✅ pass | 710 |  |
| `web.nav.dashboard_returns.C` | web | ✅ pass | 710 |  |
| `web.nav.home.A` | web | ✅ pass | 706 |  |
| `web.nav.home.B` | web | ✅ pass | 723 |  |
| `web.nav.home.C` | web | ✅ pass | 719 |  |
| `web.nav.logout.A` | web | ✅ pass | 1314 |  |
| `web.nav.logout.B` | web | ✅ pass | 1322 |  |
| `web.nav.logout.C` | web | ✅ pass | 1321 |  |
| `web.nav.services_forms.A` | web | ✅ pass | 1329 |  |
| `web.nav.services_forms.B` | web | ✅ pass | 1327 |  |
| `web.nav.services_forms.C` | web | ✅ pass | 1326 |  |
| `web.nav.services_returns.A` | web | ✅ pass | 1343 |  |
| `web.nav.services_returns.B` | web | ✅ pass | 1345 |  |
| `web.nav.services_returns.C` | web | ✅ pass | 1330 |  |
| `web.returns.next_page.A` | web | ✅ pass | 922 |  |
| `web.returns.next_page.B` | web | ✅ pass | 938 |  |
| `web.returns.next_page.C` | web | ✅ pass | 727 |  |
| `web.returns.page_three_then_back.A` | web | ✅ pass | 1621 |  |
| `web.returns.page_three_then_back.B` | web | ✅ pass | 1610 |  |
| `web.returns.page_three_then_back.C` | web | ✅ pass | 1417 |  |
| `web.returns.period.A` | web | ✅ pass | 727 |  |
| `web.returns.period.B` | web | ✅ pass | 712 |  |
| `web.returns.period.C` | web | ✅ pass | 734 |  |
| `web.returns.period_then_search.A` | web | ✅ pass | 1370 |  |
| `web.returns.period_then_search.B` | web | ✅ pass | 1382 |  |
| `web.returns.period_then_search.C` | web | ✅ pass | 1396 |  |
| `web.returns.search.A` | web | ✅ pass | 735 |  |
| `web.returns.search.B` | web | ✅ pass | 730 |  |
| `web.returns.search.C` | web | ✅ pass | 723 |  |
| `web.returns.search_devanagari.A` | web | ✅ pass | 699 |  |
| `web.returns.search_devanagari.B` | web | ✅ pass | 715 |  |
| `web.returns.search_devanagari.C` | web | ✅ pass | 731 |  |
| `web.returns.type_then_clear.A` | web | ✅ pass | 1976 |  |
| `web.returns.type_then_clear.B` | web | ✅ pass | 1995 |  |
| `web.returns.type_then_clear.C` | web | ✅ pass | 1979 |  |
| `web.returns.view_and_close.A` | web | ✅ pass | 1645 |  |
| `web.returns.view_and_close.B` | web | ✅ pass | 1433 |  |
| `web.returns.view_and_close.C` | web | ✅ pass | 1641 |  |
| `web.returns.view_details.A` | web | ✅ pass | 753 |  |
| `web.returns.view_details.B` | web | ✅ pass | 745 |  |
| `web.returns.view_details.C` | web | ✅ pass | 741 |  |
