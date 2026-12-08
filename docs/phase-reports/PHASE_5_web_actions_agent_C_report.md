# Eval report: `web_actions` · executor `agent`

- **suite:** web_actions
- **executor:** agent
- **finished_at:** 2026-12-08T06:59:12+00:00
- **git:** 0e37255-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'web': {'ok': True, 'bench': 'web', 'variant': 'A', 'seed': 0, 'scenario': 'logged_out', 'screen': 'login', 'generation': 0, 'version': 1}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 1 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0 |
| intent_accuracy | 0.9 |
| cost_usd | 0.3138 |
| judged | 20 |
| passed | 20 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| route | 49.19 | 55.62 | 20 |
| plan | 2618 | 6997 | 31 |
| selector | 80.56 | 90.99 | 32 |
| step_perceive | 181.6 | 200.3 | 32 |
| step_act | 32.42 | 45.36 | 35 |
| step_verify | 200.5 | 403.8 | 35 |
| step_step | 679.2 | 900.1 | 35 |
| done_gate | 201.8 | 533.9 | 19 |
| second_opinion | 1481 | 2544 | 21 |
| case_wall | 9417 | 1.618e+04 | 20 |

## Gate (PRD §10.5): PASS (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 1.0 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `web.forms.date_notes.C` | web | ✅ pass | 6620 |  |
| `web.forms.hinglish_name.C` | web | ✅ pass | 4038 |  |
| `web.forms.name_email_phone.C` | web | ✅ pass | 9742 |  |
| `web.forms.state_type_agree.C` | web | ✅ pass | 17669 |  |
| `web.login.user_then_password.C` | web | ✅ pass | 9703 |  |
| `web.nav.dashboard_forms.C` | web | ✅ pass | 8518 |  |
| `web.nav.dashboard_returns.C` | web | ✅ pass | 9753 |  |
| `web.nav.home.C` | web | ✅ pass | 6617 |  |
| `web.nav.logout.C` | web | ✅ pass | 16176 |  |
| `web.nav.services_forms.C` | web | ✅ pass | 12922 |  |
| `web.nav.services_returns.C` | web | ✅ pass | 13502 |  |
| `web.returns.next_page.C` | web | ✅ pass | 4266 |  |
| `web.returns.page_three_then_back.C` | web | ✅ pass | 11993 |  |
| `web.returns.period.C` | web | ✅ pass | 5791 |  |
| `web.returns.period_then_search.C` | web | ✅ pass | 9417 |  |
| `web.returns.search.C` | web | ✅ pass | 6158 |  |
| `web.returns.search_devanagari.C` | web | ✅ pass | 5710 |  |
| `web.returns.type_then_clear.C` | web | ✅ pass | 9943 |  |
| `web.returns.view_and_close.C` | web | ✅ pass | 10344 |  |
| `web.returns.view_details.C` | web | ✅ pass | 8726 |  |
