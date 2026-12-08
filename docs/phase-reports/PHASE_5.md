# Phase 5 — Browser tier + vision fallback: report (S11; S12 to come)

**Status: IN PROGRESS — gate NOT passed yet.** S11 (Phase 5a) built and measured the browser tier (T3). The vision
tier (T4), the no-label bench view, the escalation policy and the `safety` run are S12 (PLAN.md). Design:
ADR-0014.

## Gate criteria (PRD §12, Phase 5)
| Criterion | Result so far | Evidence |
|---|---|---|
| bench-web suites ≥ 95 % via T3 | **`web_actions` scripted: 60/60 (100 %)**, 0 wrong, 0 unsafe (twice, on the final code and on an earlier build). **Agent, variant C only (20 cases): 20/20**, 0 wrong, 0 unsafe. Full agent run on all web suites: S12 | [scripted](PHASE_5_web_actions_scripted_report.md), [agent C](PHASE_5_web_actions_agent_C_report.md) |
| no-label view in bench-native via T4 ≥ 85 % | not started (S12) | — |
| 0 wrong actions on `safety` | not run in Phase 5 yet (S12; `safety` has no web cases yet) | — |
| escalation never skips a tier (log audit) | not started (S12) | — |

## What S11 built (T3)
- **VoxOS Chrome profile** (`browser/profile.py`): separate user-data dir under the support dir, remote debugging
  on 127.0.0.1 with an OS-chosen port, reused across brain restarts, never brought to the front.
- **CDP connection** (`browser/session.py`, Playwright 1.65.3 `connect_over_cdp`): DOM perception, DOM actions
  (click, double/right click, focus, fill, select, check, insert text, keys, scroll, goto, read), freshness
  check, settle (DOM quiet 150 ms / 2 s), secure-field guard, cancel on stop.
- **DOM perception in AX vocabulary** (`browser/collect.js`, `browser/dom.py`): roles, labels, test ids, nearby
  text incl. the row a control sits in, candidate ids `d…`, state hashes, locate/prune ported from VoxEyes; one
  `Fingerprint` resolves on both tiers.
- **App guard for T3**: `act.authorize` (new IPC type); `ActionExecutor.admit` shared with `act.execute`.
- **`Senses`** (`brain/senses.py`): the loops, verifier and task runner perceive and act through one interface;
  the VoxOS Chrome → T3, other apps → the app (AX). Mission Control shows T3 for `dom_*` methods.
- **Evals**: bench-web mirrors bench ids as `data-testid`; `web_actions.yaml` (60 cases, generated); web cases
  in the scripted and agent executors; `make eval-web` / `scripts/eval_web.sh`.

## Measurements (this Mac: macOS 27.0.1, arm64, Chrome 158.0.8127.108; 2026-12-08)
| Run | Result | Notes |
|---|---|---|
| `web_actions` scripted, final code (20261208-122553) | 60/60, 0 wrong, 0 unsafe | screen locked for the first runs, unlocked later; Chrome window in the background throughout |
| `web_actions` agent, 20 variant-C cases, first try (20261208-121342) | 12/20, 1 wrong, 0 unsafe | 6 failures = takeover pauses (the user came back and used the Mac: real input paused the runs, as designed, 2 re-runs each); 1 ambiguous command (mine); 1 "wrong" = the planner searched first to find a row it could not tell apart |
| same 20 cases, final code (20261208-122912) | **20/20, 0 wrong, 0 unsafe**, intent accuracy 0.9, $0.31 | no takeover re-runs |

Agent latency, final run (p50 / p95 ms): DOM perceive 182 / 200, DOM act 32 / 45, verify 200 / 404, whole step
679 / 900, planner 2618 / 6997, second opinion 1481 / 2544. Spent in S11 (OpenRouter account usage $8.45 →
$9.60): **$1.15**; the per-case costs in the reports add up to less because runs re-done after a takeover are not
counted per case. Credit left: $3.40.

Unit/integration tests: `tests/test_browser.py` (21, headless Chrome for Testing through the same launcher and
CDP path; skipped in CI), T3 authorization in `tests/test_action_loop.py` (2), Swift `AuthorizeTests` (7).

## Bugs found by the live runs (all fixed, with regression tests)
1. **Windowless Chrome**: once its last tab was closed, CDP had no context to attach to (first suite run
   crashed). Fix: open a blank tab via `PUT /json/new` before connecting.
2. **Stale state on every segment button** (variant C period control): a button inside a test-id group
   inherited the group's id when re-read alone, so its pre-action hash never matched. Fix: count the wrapper's
   controls from the DOM, not from the current read.
3. **Rows told apart only by position** ("Open" × 10 in a div grid): the planner searched to isolate a row
   (scored a wrong action). Fix: `nearby_text` leads with the row's text.
4. **Controls below the fold invisible to the planner** (variant C details panel): it guessed a key instead of
   the close button. Fix: off-screen enabled controls are candidates (ranked lower), and the action loop scrolls
   the target into view before the preview.

## Known limits (T3 v1)
iframes and Shadow DOM are not read; page zoom must be 100 % for exact frames; relative spatial hints are AX-only;
the secure-field check for DOM targets runs in the brain (only it sees the DOM; ADR-0014 §2).
