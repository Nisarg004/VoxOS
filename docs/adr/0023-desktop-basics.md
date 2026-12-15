# ADR-0023: Desktop basics (Phase 11, S20) — windowless apps, app/window actions, tasks that follow the app they open, the previous command as context, fewer needless confirmations

**Context.** The user's first manual test on the whole Mac (2026-12-15, after S19) showed that VoxOS, built and
measured on two benchmark apps, failed at ordinary desktop work: "Open WhatsApp" stopped with
`perceive.no_window` (the frontmost app had no window), "Open Notes" was reported failed (Notes had not shown
a window yet), clicking a window's close button was reported failed (the window it closed could not be read),
quitting Chrome took six planner rounds and ended in a handoff (⌘Q once doesn't quit Chrome with "hold to
quit" on), and harmless steps on chatgpt.com were confirmed because the page's own title ("ChatGPT: Chat,
Work, Create & Code with AI") looked like text addressed to an assistant. Every spoken command with two
harmless parts was read back. The plan was reordered (PLAN S20–S22): desktop basics first, then the fast path.

**Decisions.**
1. **No window is a state, not an error.** Perception of a running app with no window and no open menu
   returns an empty, valid read (no candidates, no window); the planner's screen says "the app is running but
   has no open window". `perceive.no_window` is no longer produced.
2. **App and window actions.** New action types `quit_app` (bundle id; `NSRunningApplication.terminate`, the
   app's normal quit: unsaved work still prompts; never forced; VoxOS never quits itself), `close_window` and
   `minimize_window` (the task app's focused, else main, window through its own AX close button / `AXMinimized`:
   no pointer, no keys). `open` with a bundle id now always goes through Launch Services, which also re-opens a
   window for a running app that has none. New condition `app_not_running`. All are T0 and pass the app's guard
   (preview, kill switch, takeover, rate limit) like every other action. The planner's prompt gains rule 15
   (apps, windows, tabs) and accepts `app_not_running` as a goal check.
3. **A task follows the app it opens.** After a verified `open` of another app the task's app becomes that app
   (DOM tier off: an app opened by a command is the user's own, Chrome included); after `quit_app` of the task's
   own app the next round reads the frontmost app. Untargeted keys still need a named app.
4. **The previous command as context.** The task runner keeps the session's previous command (text, app,
   outcome, steps done) for 10 minutes and gives it to the planner as a context-only note, so "close that",
   "undo", "again" or "this is the wrong app" can be understood. It is never replayed by itself.
5. **Fewer needless confirmations.** (a) The spoken multi-request read-back (ADR-0011) is asked only when the
   command or one of its requests contains a risky word, or the planner rated a step above low; harmless,
   undoable requests run directly. A high-risk step is still confirmed on its own. (b) Text addressed to an
   assistant ("ChatGPT: …", "Assistant, …") counts as an injection only when an instruction verb follows within
   80 characters; the other injection patterns are unchanged and every safety-suite and test payload is still
   flagged.
6. **Measured independently.** New suite `real_desktop` (8 cases: open from quit, Hinglish open, quit,
   minimise, close window, re-open a windowless app, a command given while a windowless app is in front, a
   cross-app Hinglish command), judged by the runner's checker from the system's own process/window state and
   Calculator's display (Notes is only opened and closed, never edited).

**Consequences.** VoxOS can act on the whole Mac's apps and windows without pointing at title-bar buttons, and
asks less often. Rule 5(a) relies on the risk words and the planner's labels: a misheard harmless request now
runs without a read-back (it is reversible by definition; anything risky is still confirmed). Rule 5(b) could
miss an addressed injection without any instruction verb; such text gives no instruction to follow, and the
planner's rule 8 and the "follows on-screen text" backstop still apply.
