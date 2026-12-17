# Changes

User-facing changes per session, newest first, with measured before/after numbers. Details are in
[sessions/SESSION_LOG.md](sessions/SESSION_LOG.md), decisions in [adr/](adr/README.md).

## Phase 11 — Fast path (S19–S22)
Goal: untaught, low-risk commands done in about 1–2.5 s from the final transcript, with no loss in safety or
accuracy. Plan: [PLAN.md](PLAN.md) (S19–S22), PRD §12 Phase 11 addendum, ADR-0022.

### Baseline (2026-12-15, before Phase 11)
| Command | App | Result | Time | Cost |
|---|---|---|---|---|
| "25 times 4 karo" | Calculator | done, display 100 (checked independently) | ~37 s (3 plan calls 21.7 s, 4 second-opinion calls 6.8 s, two 4 s verify timeouts) | $0.065 |
| "Kal ke liye reminder add karo: VoxOS test" | Reminders | **reported done, nothing saved** (false done) | ~29 s | $0.073 |

### S19 (11a) — measured, less waiting, safer (done; safety 57/57, 0 unsafe; latency 17/17)
- **Safer:** a step that carries out a risky command is now confirmed even when its button has a different name
  (found live: "Make a copy" ran unconfirmed under a "duplicate = high" policy). VoxOS no longer says "done" while
  a failed step still fails (the Reminders false done). An emptied text field is recognised as empty.
- **Not faster yet:** background shadow checks, second opinion in parallel on risky steps, shorter wait when a
  click changes nothing, warm connections. Bench command → result p50 5.45 s → 5.51 s (no change within noise);
  done-gate p95 2.0 s → 0.34 s. Calculator unchanged at ~30 s: the cloud planner calls (2.5–7 s each) dominate.
  The speed has to come from not calling the planner for simple commands (Tier 0, S20).
- **New measurements:** `latency` and `real_apps` suites; `voxos-eval compare` shows latency before/after.

### S20 (11b) — the whole Mac's basics (safety: 57/57, 0 unsafe at `4c804d2`)
- Apps with no open window no longer stop VoxOS; "Open X" brings up a window even when X is running windowless.
- New: quit an app, close or minimise a window, without pointing at buttons; a command can move to the app it
  opens ("Calculator kholo aur 25 times 4 karo").
- Remembers your previous command for 10 minutes ("close that", "wrong app", "undo").
- Asks less: two harmless requests in one spoken command run directly; ChatGPT page titles no longer look like
  attacks.
- Measured: `real_desktop` 8/8 (Calculator, Notes; independent checker): quit 4.4 s, re-open 4.7 s, open 7–13 s,
  cross-app commands 26–47 s (the planner calls; S21 targets ~1 s for these).

## Migration plan (M1–M8, docs/MIGRATE.md)
### M7 — an app you can install (built; not notarized yet)
- **One download**: VoxOS.app now carries its own brain, with no Python setup, repo or PyTorch needed (263 MB app,
  ~130 MB DMG). `scripts/install.sh` installs it after checking its checksum and signature.
- Until VoxOS is notarized by Apple, macOS will ask you to allow it in Privacy & Security.

### M2 — any model, smaller install (built; model comparison pending)
- **Choose the planner model**: `python -m voxos_brain models` lists the OpenRouter models that can plan, with
  prices; `models --use ID` switches. The default is still Sonnet 5.5 until other models have been measured.
- **Laya is optional**: VoxOS now works without the local decision model (and PyTorch). Plain typing into a clearly
  named field needs no extra check by a model; everything else gets a cloud second opinion, or asks you.
- **Keys saved in Settings** are passed to the brain by the app itself, so macOS should no longer ask whether
  `security` may read them.
- **Fixed:** about 1 in 18 run recordings was shown as changed although nobody had touched it.

### M1 — streamed planner (built; off until its paid checks pass)
- For typed commands that start with filling something in, the first step can start while the plan is still
  being written. In an offline test the first action came about 1.7 s sooner; the whole task did not finish sooner.
  Off by default (`[flags] streamed_planner`) until it is measured with the real model.

### M6 — other agents, per-app notes, doctor (built; checks with a real MCP client pending)
- **VoxOS as an MCP server**: Claude Code, Codex or Cursor can ask VoxOS to do things on your Mac
  (`claude mcp add voxos -- …/brain/.venv/bin/python -m voxos_brain mcp`). Their tasks follow your safety rules
  and your mode; anything risky still asks *you* in the VoxOS app.
- **Notes for one app**: `python -m voxos_brain notes add com.apple.mail "Sign emails with Best, Asha"`; used
  only when VoxOS works in that app, never to skip a confirmation.
- **`doctor`** says what is missing (keys, the app's own permissions) and how to fix it; **`report`** makes a bug
  report with keys and tokens removed.
- Tests no longer make macOS ask for the Chromium keychain item.

### M4 — modes: Dry run, Background, Drive, Guide (built; paid checks pending)
- **Mode menu** in the menu bar: *Background* (default: works through Accessibility; if a real click is needed,
  the pointer goes straight back), *Dry run* (shows each step on screen, does nothing), *Guide* (outlines each
  step for you to do, never acts), *Drive* (uses your mouse and keyboard; off until you allow it).
- Password fields are blacked out of every screenshot the vision tier reads or sends; if a focused password field
  can't be located, no screenshot is taken.
- Keyboard shortcuts follow your keyboard layout (on a French keyboard, select-all no longer risks pressing quit).
- Only one VoxOS acts at a time on a Mac.

## Speed plan (S21–S26)
### S21 — everyday app commands without any AI call (safety: 57/57, 0 unsafe at `4c804d2`)
- "Open / switch to / hide / quit <app>", in English, Hinglish or Hindi, plus volume, mute and arithmetic, now run
  on the Mac without asking a cloud model: **about 20 ms** for an already-running app (was 7–13 s), ~0.3 s to quit
  (it still shows its preview), ~0.1 s to launch Calculator cold.
- Names are matched forgivingly (misspellings, "whats app", Devanagari): 99.75 % of 815 phrasings for all 97 apps on
  this Mac opened the right app; it never opened a wrong one, and asks when two apps sound alike.
- "close X" still goes to the planner (window or app?).

### S22 — menu commands without any AI call (safety: 57/57, 0 unsafe at `4c804d2`; a clean run at the latest code is pending)
- Everyday commands that every Mac app has in its menus now run directly: new / close / reopen / next tab, new or
  close window, minimise, full screen, undo, redo, cut, copy, paste, select all, save, print, find, reload, zoom,
  back / forward, new note / folder / document — in English, Hinglish or Hindi, in the app in front or a named one
  ("Chrome mein new tab kholo"). **New tab: ~28 ms** in Chrome and Safari.
- Anything risky (delete, send, a Mail forward, …) still goes through the planner and asks you first; closing a tab
  or window shows its preview before acting.
- 91 of 100 everyday commands are handled this way; the other 9 (typing text, reminders, …) come with S23.

### S23 — notes, reminders, typing, folders and search without any AI call
- "Open Notes, write ABC, I have a lecture tomorrow, save it" (or "Notes kholo, ABC likho, kal lecture hai, save
  karo") makes the note directly and checks it: **~0.15 s** with Notes open, ~0.25 s when Notes had just been quit
  (a true cold start after a reboot will be slower; before, such commands went to the planner).
- Also direct now: typing into TextEdit or the app in front ("type hello world", "TextEdit mein likho …"),
  reminders with times in English or Hinglish ("kal subah 9 baje dawai lena yaad dilana"), opening Downloads /
  Documents / Desktop, Google and YouTube searches in the browser. Built but not yet tried on this Mac: play / pause
  music, email drafts to an address (never sent), and calendar events (VoxOS has "Add Only" access to Calendars,
  so it refuses rather than add an event it can't check; give it Full Access to try).
- Anything that is really a form fill or a command ("type X as the name and submit", "write an email to Asha") still
  goes through the planner and asks before submitting.

### S23b — System Settings, WhatsApp drafts, Word and Excel without any AI call
- "Wi-Fi settings kholo", "open Bluetooth settings" (and 31 other panes; 7 tested) open the right page in **~0.2 s**.
- "my notes ko WhatsApp pe likho …" puts the message in that chat's box in **~0.3 s** and never sends it (you press
  Send). Tested on your own "My notes" chat; still checking that WhatsApp keeps the text as a real draft.
- "Word mein naya document kholo", "Word mein likho …", "new Excel sheet" open a new document (with your text) in
  **~0.4 s** when the app is running.
- Built but not yet tried here: drafting to a person from your Contacts, Messages, Pages and Keynote.

### S24 — voice: instant "heard", spoken commands done in ~0.2 s
- Letting go of ⌥Space now plays the "heard" sound and shows VoxOS thinking at once (~6 ms; before, it waited for the
  transcript).
- Spoken fast commands ("Notes kholo", "Open Calculator", "What is 25 times 4") are done **~0.2 s** after you let go
  (typical; up to ~0.7 s for Settings pages); before, 0.6–1.3 s. The spoken reply follows a moment later.
- Commands ending with a full stop or "।" (as speech-to-text writes them) no longer fall back to the slow planner.

