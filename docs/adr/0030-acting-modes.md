# ADR-0030: Acting modes, password-masked vision frames, layout-aware keys, one acting VoxOS

- Status: Proposed (M4, 2026-12-18): built and tested with free tests; accepted when the user reviews it and the paid
  gates pass (MIGRATE.md §6). §4 changes the M4 gate (pointer put back, not never moved): the user's call.
- Source: [MIGRATE.md](../MIGRATE.md) §3 A7–A9, A13 and §4 P0 (modes), after the Freefall review (ADR-0029).

## Context
VoxOS acted in one way only. Users had no way to see a plan without it running, to be shown how to do something
themselves, or to keep VoxOS off their pointer. Vision-tier (T4) frames could include password fields' pixels,
`key_combo` used US key positions on every layout (on AZERTY `cmd+a` would press cmd+q), and two VoxOS copies
could act on one screen at once.

## Decisions
1. **Four acting modes, owned and enforced by the app** (ADR-0006: safety checks live in the app).
   `ActingMode` in `shared/schemas/common.json`: `dry_run`, `background` (default), `drive`, `guide`.
   - Chosen in the menu (Mode submenu); kept in the app's defaults (`ModeSettings`: `acting.mode`,
     `acting.driveAllowed`). `VOXOS_ACTING_MODE` overrides it for evals and live tests (`drive` then counts as allowed).
   - **Drive needs an opt-in** ("Allow Drive mode"); without it Drive falls back to Background.
   - `ActionExecutor.admit` (so also the fast path, skills, batch, and `act.authorize` for the browser tier):
     **Guide** refuses every action with an effect (`mode_refused`); **Dry-run** runs the guard's admission checks
     (hold, pause, preview shown long enough) and then performs nothing (`dry_run`). It does not resolve the target
     or run the stale-state, secure-field, bundle-id, lock or rate-limit checks, which belong to acting. Reading has
     no effect and is allowed in every mode.
     `FastResponder` refuses to run a program in Dry-run and Guide.
   - Show-only modes never arm takeover detection, from a preview or from `task.update` (`GuardState.taskRunning`):
     the user is meant to move the mouse. Switching from an acting mode into a show-only one during a run stops it.
   - The menu says what Background really does: "acts through Accessibility; a needed click puts your pointer back".
   - New IPC message **`mode.state`** (app → brain, on connect and on every change): `{mode, drive_allowed}`.
     `BrainServer.acting_mode`.
2. **Show-only runs in the brain** (Dry-run, Guide): the fast path is compiled and described, never run; taught
   skills are skipped; the planner plans the current screen and `ActionLoop.show` outlines each step's target with
   a label ("Would: …" / "Step N: …") via `act.preview`, never `act.execute`, and never scrolls a page to reveal a
   target. Only the first screen's steps are shown (later screens depend on results that never happen); the
   spoken several-requests confirmation is skipped. Outcomes `dry_run` / `guided`.
3. **`mode_refused`, `dry_run`, `busy` stop the task** (cancelled, the app's own message) instead of re-planning.
4. **Background mode and the pointer: measured, and different from the plan.** MIGRATE A7 planned clicks posted to
   the target process (`CGEventPostToPid`, as Freefall's `EventPoster`), so the pointer never moves. A live probe on
   the bench (macOS 27, SwiftUI button) tried five variants (private / combined / HID source state, with and
   without the window-number fields 91/92, 0 or 60 ms between down and up, window active or not): **none reached
   the button.** Keys posted to a process do work (unchanged). So: actions go through Accessibility first, which
   never touches the pointer (most actions); when a real click is unavoidable (pointer fallback, T4), Background
   clicks through the HID stream and **puts the pointer straight back** (`MouseRoute.returning`, ~15 ms, method
   suffix `_returned`); Drive leaves it at the target (`stays`). Live test: `testBackgroundClickPutsThePointerBack`
   (the click lands, the pointer is back within 1 pt). Mouse events use a source with
   `localEventsSuppressionInterval = 0`.
5. **Password fields blacked out of vision frames** (`VoxEyes/SecureMask.swift`) before OCR, hashing, JPEG or the
   VLM: every secure text field the AX walk finds; **the focused element fails closed** (secure and unlocatable →
   no frame, `vision.secure_focus`). No Accessibility → no frame. Limits: a focused element AX can't read at all,
   or a secure field the 400 ms / 3000-node walk misses, is not masked; AX is read after the capture, so a field
   that moves in between is mis-masked. Not yet tested live on a browser password field.
6. **Layout-aware keys** (`VoxHands/KeyboardLayout.swift`): one-character keys map to the key that types that
   character on the current layout (`UCKeyTranslate`, Shift added when needed, keypad skipped); named keys and
   characters the layout lacks keep ANSI positions (on AZERTY that key types another character: known gap). The
   table is built without Cmd, so "⌘-QWERTY" layouts (e.g. Dvorak – QWERTY ⌘) pick the wrong key for shortcuts.
   Tested with a synthetic AZERTY table; the real `UCKeyTranslate` path only by a smoke test.
7. **One acting VoxOS per Mac** (`VoxGuard/ActingLock.swift`): an exclusive `flock` on
   `~/Library/Application Support/VoxOS/acting.lock` (fixed path, whatever `VOXOS_HOME` says), claimed by each
   action with an effect and released once 10 s pass with no action running (re-checked every 2 s, so a long action
   can't keep it forever); another copy gets `busy`. **Fails closed**: if the lock file can't be opened, acting is
   refused. The kernel drops the lock on exit. Known gap (before M4): the fast path activates the target app before
   `admit`, so an activation skips the lock and the pause check.

## Consequences
- Schema: `ActingMode`, `mode.state` (+ fixture), `ActErrorCode` `dry_run`, `mode_refused`, `busy`.
- Not in M4: Guide's drawings (arrows, circles: Freefall `draw.py`), a Settings page for modes (menu only), the
  onboarding dry run, a spoken guide; `vision.secure_focus` fails the T4 step (re-plan) instead of handing it to
  the user.
- The paid gate (safety suite, agent suites in each mode) runs when credit is available.
