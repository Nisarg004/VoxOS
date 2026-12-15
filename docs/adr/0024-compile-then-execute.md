# ADR-0024: Compile, then execute (speed plan S21) — VoxScript, a Swift fast path, app resolver, event verification

**Context.** [SPEED_PLAN.md](../SPEED_PLAN.md) (the user's plan) replaces the Phase 11 sessions S21–S23. Measured
cause of slowness: a model in the hot path of every command (S20: "Open Calculator" 3.7 s, 2.4 s of it one
planner call; a cross-app command 46 s, 76 % cloud calls). PRD §5 assumed every command is planned by the cloud
planner; PRD §10.5 asks for T0 actions ≤ 300 ms. This ADR records the S21 part; later sessions add theirs.

**Decisions.**
1. **VoxScript** (`shared/schemas/voxscript.json`): a program of typed steps `{id, op, app, args, after, risk,
   reversible}` that every compiler tier outputs. Ops come from a capability registry; an unknown op is a compile
   error. Each op carries its own postcondition, so no tier writes checks for known ops.
2. **A Swift fast path in the app** (`VoxHands/Fast/`): T0 grammar, app resolver, executor and event verifier.
   Until speech moves to Swift (S24), the brain, which runs STT, sends the final transcript to the app
   (`fast.run`; one local IPC hop, p95 < 10 ms) before anything else. The app answers `handled`, `ask` (an app
   name with two close matches: the brain asks a one-word choice) or `pass` (the brain's existing path runs,
   unchanged). The brain writes the audit record of a fast run (`route_source = "fast"`, same hash chain).
3. **Every fast action passes the existing guard** (`ActionExecutor.admit`: hold, pause, kill switch, takeover,
   rate limit). **PRD change (§4 preview):** low-risk, reversible fast-path ops show their preview *while* acting
   (preview 0 ms, which the guard already allows for low risk) instead of 250 ms before; medium/high-risk ops keep
   the 250 ms preview before acting, and high risk still needs the user's confirmation (S21 has no high-risk op).
4. **S21 ops:** `app.open` (launch or activate via Launch Services), `app.activate`, `app.hide`, `app.quit`
   (medium: the app's own quit, unsaved work still prompts), `url.open`, `audio.volume_set`, `audio.volume_step`,
   `audio.mute` (CoreAudio, default output), `math.eval` (exact arithmetic, answer spoken; not used when the
   task's app is Calculator: its display is the user's expectation there). New action types `hide_app`,
   `set_volume` for the guard.
5. **App resolver:** index of installed apps (standard application folders) and running apps with display/file
   names, built-in aliases (English, Hinglish, Devanagari), Devanagari→Latin transliteration and a phonetic key;
   scoring exact → alias → transliteration → phonetic → fuzzy; when the top two are close it never guesses.
6. **Verification by events:** NSWorkspace activate / launch / hide / terminate notifications (subscribed before
   acting), CoreAudio read-back, op return values; op-specific timeouts. No fixed sleeps in the fast executor.
7. **Clocks:** T_done = command received by the brain → verified done (the `total` latency stage); each fast run
   also reports compile time and per-step channel, start/end and verify event (waterfall, SPEED_PLAN §6).

**Consequences.** Class A commands no longer call any model. The brain stays the single entry point for commands
in S21–S23 (one IPC hop). The fast path covers only what T0 parses with confidence; everything else is unchanged.
A misheard app name resolves to a close match or to a question, never to a silent guess below the threshold.
