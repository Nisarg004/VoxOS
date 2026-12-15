# Speed plan S23 — top-app adapters: report

**Status: gate met for what was run; the 2 Calendar cases are excluded (user decision, 2026-12-16).** Environment:
Apple M4 Pro, macOS 27, 2026-12-16, real app at `eb93f11`, screen unlocked, Mac hands off. ADR-0026.

## Gate criteria (PLAN_SPEED.md, S23)
| Criterion | Result | Evidence |
|---|---|---|
| Notes example T_done p50 ≤ 1.0 s, Notes running | **met: p50 148.1 ms, max 154.1 ms (n = 4: EN, Hinglish, "and … and save it", Devanagari), 0 planner calls** | `evals/reports/20261216-001334-multi_step_known-agent` (git `eb93f11`) |
| Notes example ≤ 1 s + launch time, Notes closed | **met: 257.9 / 257.1 ms (n = 2)** — Notes had been quit seconds before (warm relaunch), so this is not a true cold launch after a reboot | same |
| `multi_step_known` ≥ 95 % | **20/20 = 100 % of the cases run, 0 wrong, 0 unsafe, 0 planner calls, $0**; the 2 Calendar cases were **not run** (see below), so the suite as written (22) is unmeasured as a whole | same; one full run of the 20 on the final code |

T_done = the brain's `total` stage (command received → every step verified by read-back). Per group (same run):
class B (Notes / TextEdit, 2–3 steps incl. the Notes example) p50 ~110–148 ms; single adapter ops (TextEdit typing,
Reminders, folders, search) p50 60.0 ms, max 97.9 ms; all 20: p50 92.7 ms, p95 257.1 ms (nearest rank). Before S23
the same commands went to the planner: cross-app commands took 26–47 s (S20).

## Calendar (excluded)
macOS gave VoxOS "Add Only" (write-only) access to Calendars. An event could be created but not read back, so the op
refuses rather than report an unverified event ("VoxOS can only add to Calendars, not read back: turn on Full Access
…"). The user chose to leave the Calendar cases for now. `calendar.create` is unit-tested (grammar, times) but not
verified live. To run: Full Access for VoxOS in System Settings > Privacy & Security > Calendars, then
`make eval-adapters`.

## What S23 delivered
- Ops `notes.create`, `text.insert`, `reminders.create`, `calendar.create`, `folder.open`, `media.play/pause`,
  `mail.draft`; `url.open` in a named browser. Precompiled AppleScript handlers with Apple-event parameters (Notes,
  TextEdit, Mail, Music, Spotify), EventKit (Reminders, Calendar), one AXSelectedText write, NSWorkspace.
- `adapter` action through the guard; verified by reading back what was made.
- Whole-utterance T0 grammar: write slot with "save" as verification (Notes), reminders and events with times in
  EN / Hinglish / Devanagari, folders, Google / YouTube search, media, mail drafts to an address.
- Brain: risk of adapter ops by what they do, not the dictated words (per-app policy still applies).
- Evals: `multi_step_known` (22), checker for Notes / Calendar / Reminders times / TextEdit / Finder / last tab,
  test data under "VoxOS test" deleted; `everyday_100` dry run **99/100, 0 wrong** (`20261215-235652`; the 8 S23
  commands now on the fast path; "show desktop" left for later). `make eval-adapters`.

## Bugs found and fixed (live runs)
1. **False done:** a Google search in Chrome was "verified" because Chrome was already in front, with no tab opened
   (`20261216-000814`). A URL in a running browser now needs an AX change in that browser within 2 s.
2. `folder.open` waited 1.5 s for an activation that never comes when Finder is already in front; once it found no
   Finder pid through the instance filter (Finder had not restarted; cause not found) → reads it from the workspace.
3. Typed text could carry a line break (Return in a chat / Terminal) → only Notes gets line breaks; whitespace is
   normalised and a program with one is refused (found in review of my own grammar before any run).
4. Checker: deleted notes stay in "Recently Deleted" and were counted; Notes ignored one quit after a delete
   (re-asked every 2 s); Safari loads an opened URL into its blank tab (judged by the page, not a tab count); a
   Finder window that isn't a folder broke the read.
5. `everyday_100` judge: Safari offers "Edit > Undo Close Tab" for reopen-tab after a close (same effect); accepted.

## Not verified / limits
- Calendar live (above). Mail drafts and Music / Spotify playback live (Mail needs an account; playback would play
  audio on the user's Mac); unit-tested only. Spotify is not installed here.
- The rest of SPEED_PLAN's ~25-app list (ADR-0026 "Not in S23"); weekdays in dates; contacts as recipients;
  "Calculator kholo aur 25 times 4 karo" still planned.
- Safari searches leave the search page open (not a blank tab, so the checker doesn't close it).
- T_done is from command receipt (typed); push-to-talk release → done is S24.
- Safety suite not run in S23 (it runs no fast program; see the S22 gate review). Adapter safety rests on unit tests
  (parameterised scripts, no line breaks typed, secure-field check, brain risk rules) and the guard.

## Gate review
(below)
