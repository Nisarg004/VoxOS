# M4: Acting modes, password-masked vision, layout-aware keys, one acting VoxOS: report

**Status: built, gate pending (paid runs).** Everything below was tested with free tests only (unit tests, the
bench's live AX tests, `make check`). The paid parts of the gate (safety suite and agent suites in each mode) wait
for credit (MIGRATE.md §6, user decision 2026-12-18). Environment: Apple M4 Pro, macOS 27, 2026-12-18. ADR-0030.

## Gate (MIGRATE.md §6, M4) and what was checked
| Criterion | Result | Evidence |
|---|---|---|
| Each mode enforced *in the app* (tests) | **met (unit), after the review fixes:** Guide refuses click / type / keys / set value / scroll / open / quit / adapter and browser `act.authorize` (`mode_refused`); reading is allowed; Dry-run runs the guard's admission checks (hold, pause, preview), then does nothing (`dry_run`), not the acting checks; show-only modes never arm takeover (preview *and* `task.update`, fixed after review); Drive without the opt-in is Background; switching from an acting mode to a show-only one mid-run stops it. The fast path's own show-only refusal has no Swift test | `ModeTests` (8), `ModeStateTests` (9) |
| 0 real pointer moves in Background on the bench | **not met as written; proposed change (user's call):** a click posted to the process never reached a SwiftUI button (5 variants, live probe), so Background clicks through HID and puts the pointer back; live: the click lands and the pointer is back within 1 pt (2/2 runs). Most actions use Accessibility and never touch the pointer | `GuardLiveTests.testBackgroundClickPutsThePointerBack`; ADR-0030 §4 |
| Password-mask tests (fail closed) | **partly met (unit):** geometry, pixels, nested fields, and the refusal decision (`SecureMask.refusal`); fail-closed covers only a focused secure field with no frame (limits in ADR-0030 §5); never run live on a browser password field | `SecureMaskTests` (6) |
| AZERTY test | **met with a synthetic AZERTY table (unit); real layouts only smoke-tested:** `cmd+a` → AZERTY's A key (12), not ANSI 0 (= cmd+q there); shifted digits add Shift; missing characters fall back to ANSI; keypad skipped; this Mac's real layout is readable | `KeyMapTests` (6) |
| One acting VoxOS (A13) | **met (unit), after the review fixes:** a second holder gets `busy`; free again after release; release re-checked until idle; fails closed without its file | `ModeTests.testAnotherActingCopyMakesActionsBusy`, `ModeStateTests.testActingLockIsExclusiveAcrossHolders` |
| Brain: show-only runs, stop codes | **met (unit, fake app):** Guide previews "Step N: …" on each target and never executes; Dry-run says "Would: …" and only plans this screen; fast path described, not run; no spoken-requests confirmation; `mode_refused` / `busy` / `dry_run` stop without re-planning | `brain/tests/test_modes.py` (9) |
| `make check` | **exit 0**: brain 648 passed + 23 skipped, runner 62, all Swift suites | this commit |
| Safety suite, agent suites per mode | **pending (paid)** | — |

## Live checks run (bench-native, hands off)
- `VOXOS_LIVE_AX=1 swift test --filter GuardLiveTests`: 3/3 passed, twice (pointer-return click, safe paste,
  secure fields never typed into).
- The process-routed click probe (removed after the run): private / combined-session / HID-system source state,
  window fields on/off, 0/60 ms down-up gap, window active: **0/5 reached the button.** An earlier run's pointer
  readings moved while the user was using the Mac; the probe's verdict is about the click, not the pointer.

## Not done in M4 (carried forward)
- Guide's drawings (arrows, circles, highlight) and a spoken walkthrough; a Settings page for modes (the menu has
  them); the onboarding dry run (P0 list, M6).
- `vision.secure_focus` fails the T4 step (re-plan) instead of handing it to the user.
- Live check of the vision mask on a real password field in a browser; the whole flow (menu → mode.state → brain)
  through the real app (needs a paid planner call for Guide/Dry-run on a planned command; a fast-path command in
  Dry-run is free and can be tried by hand).

## Independent gate review (2026-12-18) and fixes
Verdict: gate not met (as reported: built, pending). Found and fixed in the follow-up commit:
1. **Guide stopped as soon as the user moved the mouse**: `task.update` running armed takeover in every mode.
   Now `GuardState.taskRunning()` never arms in Dry-run/Guide (test). Switching Dry-run ↔ Guide stops nothing (test).
2. The acting lock could stay held while a long action ran; release is now re-checked every 2 s. It failed open
   without its file; now fails closed (test).
3. Dry-run's checks were overstated in the docs (corrected: admission checks only).
4. The menu promised "your pointer stays put": now says a needed click puts it back.
5. The brain no longer scrolls a web page to reveal a target when it believes a show-only mode is on (action loop,
   skill replay); the app refused the action anyway.
Recorded, not fixed: mask limits (ADR-0030 §5), keyboard-layout gaps (§6), the fast path activating the target app
before `admit` (pre-M4), no saved artifact for the live results or the deleted 5-variant probe (only this report's
prose), the real menu → `mode.state` → brain flow never run through a rebuilt VoxOS.app, the M4 gate change to be
approved by the user.
