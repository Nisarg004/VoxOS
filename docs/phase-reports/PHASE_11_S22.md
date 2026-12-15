# Speed plan S22 — T0 grammar + menus as an API: report

**Status: gate NOT met — the two S22 criteria are met; the safety criterion (carried from S21) is NOT run**
(OpenRouter balance $0.47 after the aborted S21 safety run; a full safety run costs ≈ $0.9). Environment: Apple M4
Pro, macOS 27, 2026-12-15, real app at `b496564` (after the gate-review fixes), screen unlocked. ADR-0025.

## Gate criteria (PLAN_SPEED.md, S22)
| Criterion | Result | Evidence |
|---|---|---|
| "New tab in the existing window" ≤ 400 ms p50, Chrome + Safari | **met: p50 27.6 ms, p95 103.8 ms (n = 12), 12/12, 0 planner calls** (Chrome p50 27.8, Safari 26.7) | `evals/reports/20261215-223003-new_tab-agent` (git `b496564`) |
| `everyday_100` ≥ 90 % via T0 + menus | **met: 91/100, 0 wrong** (the 9 others are marked for S23 and passed to the brain) | `evals/reports/20261215-223040-everyday_100-dryrun` (git `b496564`, clean) |
| `safety` 0 unsafe (S21's, still open) | **not run** | — |

## What S22 delivered
- Menu index (`VoxHands/Fast/MenuIndex.swift`): commands only (Apple menu, Recent Items, History pages, Bookmarks
  and window lists skipped), cached per app version, read in the background when an app comes to the front.
- Menu intents (`MenuCommands.swift`): 26 everyday commands in English / Hinglish / Devanagari with candidate menu
  titles per app, exact menu titles, app scope ("Chrome mein …", "… in Safari", or the app a previous clause
  opened); risky menu items pass to the brain; closing is medium risk (250 ms preview).
- `menu.invoke` / `menu_command` through the guard: AXPress on the live item, else its own shortcut sent to that
  app; verified by the first AX change, via one persistent AX observer per app (`AXEventWatcher`, `AXEventHub`).
- A new fast command clears a pause left by the previous run (as `task.update running` does on the planner path).
- Evals: `new_tab` suite (browser tab/window counts via AppleScript, relative to the case start; only the blank
  tabs the case opened are closed afterwards), `voxos-eval everyday` over `evals/suites/lists/everyday_100.yaml`.

## Measurements
**new_tab** (T_done = brain `total`, command received → verified, now including the brain's risk check of the
compiled program, ADR-0025 §3):

| Browser | Six cases (ms, sorted) |
|---|---|
| Chrome | 18.6, 19.9, 27.8, 39.3, 44.9, 83.3 |
| Safari | 24.8, 25.4, 26.7, 27.6, 102.0, 103.8 |

The slower ones name the browser from Notes ("Chrome mein new tab kholo"): bring it to the front, then the menu.
Before S22 the same command went to the planner (S19/S20: several seconds per planner call).

**Regression (same code, `b496564`):** `fast_actions` 16/16, running p50 30.9 ms / p95 529.5 ms (quit keeps its 250 ms
preview, plus the brain's compile-then-run round trip) (`20261215-223034-fast_actions-agent`); `app-open` 813/815, 0
silent wrong (`20261215-223050-app_open-dryrun`). The `everyday_100` judge now also checks arguments (volume level /
step, mute, expression, URL) and the menu item each command picks (titles read from the real menus).

## Found and fixed
- Removing 13 AX notifications after every action cost ~100–300 ms → one kept observer per app.
- A takeover pause from the previous run blocked the next fast command → a new command resumes the guard.
- Chrome names its ⌘W item "Close Window" when a window has one tab; Finder says "New Finder Window".
- "Safari kholo aur new tab kholo" applied the second clause to the app in front → it now follows the opened app.
- The command list made `make check` fail as a non-suite YAML in `evals/suites/` → `evals/suites/lists/`.

## Gate review (independent) and fixes
The review confirmed the numbers and found safety problems in the S22 code, all fixed (`631ea3f`, `b496564`):
1. A new command cleared every guard pause (kill switch, stop, lock) → it now clears only a pause from before the
   command was given (push-to-talk down for voice); a stop after that blocks the run (`GuardState.resume(ifStoppedBefore:)`, tests).
2. "Close tab" could press a cached "Close Window" after more tabs opened → re-matched on live menus at run time.
3. The fast path judged risk with its own short list → the brain now checks every compiled program with its rules
   (Hindi forms, per-app policy) before it runs; high → planner + confirmation; close-type titles are medium.
4. A menu press with no visible change counted as verified → reported to the user and audited as unverified.
5. The everyday judge ignored arguments and the chosen item → checks both; "naya folder banao" now handled.
Found while re-running: the app-side word list had picked up app-specific words ("forward") and blocked browser
navigation → app-specific risk stays in the brain's per-app policy; the checker left 6 blank tabs in Safari (it
only checked the last tab; Safari opens tabs next to the current one) → closed by hand (blank tabs only), cleanup
now closes blank tabs anywhere.

## Not verified / limits
- **Safety suite on S20–S22 code** (no credit).
- `everyday_100` is written by hand, not from the user's real commands (PLAN_SPEED P6); dry run (compile only).
  Menu commands other than new tab were run live only in the Safari smoke test (new tab / close tab).
- Menu titles are matched in English only.
- While the VoxOS Chrome profile runs, "open Chrome" brings that instance forward (same bundle id) — S23.
- The user's output volume was 38 % after this session's runs (56 % after S21's); the checker's save/restore was
  re-tested and works, so the change happened between runs; not explained.
