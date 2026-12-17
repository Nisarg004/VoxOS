# M4: Acting modes, password-masked vision, layout-aware keys, one acting VoxOS: report

**Status: built, gate pending (paid runs).** Everything below was tested with free tests only (unit tests, the
bench's live AX tests, `make check`). The paid parts of the gate (safety suite and agent suites in each mode) wait
for credit (MIGRATE.md §6, user decision 2026-12-18). Environment: Apple M4 Pro, macOS 27, 2026-12-18. ADR-0030.

## Gate (MIGRATE.md §6, M4) and what was checked
| Criterion | Result | Evidence |
|---|---|---|
| Each mode enforced *in the app* (tests) | **met (unit):** Guide refuses click / type / keys / set value / scroll / open / quit / adapter and browser `act.authorize` (`mode_refused`); reading is allowed; Dry-run runs every check, then does nothing (`dry_run`); show-only modes never arm takeover; Drive without the opt-in is Background; switching to a show-only mode mid-run stops it; a fast-path program is never run in Dry-run/Guide | `ModeTests` (8), `ModeStateTests` (6) |
| 0 real pointer moves in Background on the bench | **changed, met as changed:** a click posted to the process never reached a SwiftUI button (5 variants, live probe), so Background clicks through HID and puts the pointer back; live: the click lands and the pointer is back within 1 pt (2/2 runs). Most actions use Accessibility and never touch the pointer | `GuardLiveTests.testBackgroundClickPutsThePointerBack`; ADR-0030 §4 |
| Password-mask tests (fail closed) | **met (unit):** geometry (scale, pad, clip, drop), pixels (only the rect turns black), nested secure fields found once; the focused secure field with no frame refuses the capture (code path, not exercised live yet) | `SecureMaskTests` (5) |
| AZERTY test | **met (unit):** `cmd+a` → AZERTY's A key (12), not ANSI 0 (= cmd+q there); shifted digits add Shift; missing characters fall back to ANSI; keypad skipped; this Mac's real layout is readable | `KeyMapTests` (6) |
| One acting VoxOS (A13) | **met (unit):** a second holder gets `busy`; free again after release | `ModeTests.testAnotherActingCopyMakesActionsBusy`, `ModeStateTests.testActingLockIsExclusiveAcrossHolders` |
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
