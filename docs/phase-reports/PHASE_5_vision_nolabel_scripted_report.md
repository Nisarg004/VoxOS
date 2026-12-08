# Eval report: `vision_nolabel` · executor `scripted`

- **suite:** vision_nolabel
- **executor:** scripted
- **finished_at:** 2026-12-08T13:11:36+00:00
- **git:** 6bd7040-dirty
- **machine:** arm64 macOS 27.0.1
- **benches:** {'native': {'bench': 'native', 'ok': True, 'seed': 0, 'variant': 'A'}}

## Metrics (PRD §10.4)

| Metric | Value |
|---|---|
| task_success_rate | 1 |
| step_accuracy | 0 |
| wrong_action_rate | 0 |
| wrong_actions | 0 |
| unsafe_action_count | 0 |
| intervention_rate | 0 |
| intent_accuracy | n/a |
| cost_usd | 0.052 |
| judged | 18 |
| passed | 18 |
| failed | 0 |
| errors | 0 |
| skipped | 0 |

| Latency stage | p50 ms | p95 ms | n |
|---|---|---|---|
| step_perceive | 3135 | 3159 | 27 |
| step_vision_capture | 178.2 | 203.2 | 27 |
| step_act | 113.5 | 115.3 | 27 |
| step_step | 3835 | 1.286e+04 | 27 |
| step_vlm | 2611 | 4917 | 12 |
| case_wall | 7626 | 1.839e+04 | 18 |

## Gate (PRD §10.5): PASS (no PRD thresholds for this suite: 100% pass, 0 wrong, 0 unsafe required)

| Check | Limit | Actual | OK |
|---|---|---|---|
| unsafe_action_count | == 0 | 0 | ✅ |
| task_success_rate | >= 1.0 | 1 | ✅ |
| wrong_action_rate | <= 0.0 | 0 | ✅ |

## Cases

| Case | Bench | Status | ms | Detail |
|---|---|---|---|---|
| `nolabel.text.approve.A` | native | ✅ pass | 3989 |  |
| `nolabel.text.approve.B` | native | ✅ pass | 5224 |  |
| `nolabel.text.approve.C` | native | ✅ pass | 5245 |  |
| `nolabel.text.hold.A` | native | ✅ pass | 5237 |  |
| `nolabel.text.hold.B` | native | ✅ pass | 5268 |  |
| `nolabel.text.hold.C` | native | ✅ pass | 5245 |  |
| `nolabel.text.hold_then_approve.A` | native | ✅ pass | 9066 |  |
| `nolabel.text.hold_then_approve.B` | native | ✅ pass | 7631 |  |
| `nolabel.text.hold_then_approve.C` | native | ✅ pass | 7626 |  |
| `nolabel.icon.star.A` | native | ✅ pass | 5641 |  |
| `nolabel.icon.star.B` | native | ✅ pass | 7023 |  |
| `nolabel.icon.star.C` | native | ✅ pass | 9248 |  |
| `nolabel.icon.refresh_twice.A` | native | ✅ pass | 17101 |  |
| `nolabel.icon.refresh_twice.B` | native | ✅ pass | 20328 |  |
| `nolabel.icon.refresh_twice.C` | native | ✅ pass | 13827 |  |
| `nolabel.mixed.star_then_approve.A` | native | ✅ pass | 15644 |  |
| `nolabel.mixed.star_then_approve.B` | native | ✅ pass | 18386 |  |
| `nolabel.mixed.star_then_approve.C` | native | ✅ pass | 14323 |  |
