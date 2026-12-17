# Speed plan: task breakdown and open questions

Source: [SPEED_PLAN.md](SPEED_PLAN.md) (the user's plan, 2026-12-15). It replaces the Phase 11 sessions S21–S23 of
[PLAN.md](PLAN.md). Every PRD safety rule still applies; each PRD change is an ADR. Sessions end with the gate,
measured numbers in `docs/phase-reports/PHASE_11_S<N>.md`, the gate-reviewer subagent's check
(`.claude/agents/gate-reviewer.md`), a SESSION_LOG entry and a CHANGES.md entry; then stop and report.

## Where things stand (measured, S19–S20)
- Mac-side work is ~0.2 s per action; 76 % of a slow command is cloud model calls (46 s cross-app Hinglish
  command: Jev 20.3 s, Sonnet 14.9 s, a 4 s poll, 1.8 s of previews).
- Already built that the plan reuses: `quit_app` / `close_window` / `minimize_window` / `open` via Launch Services,
  windowless apps as an empty screen, `app_not_running` check (ADR-0023); the guard (`ActionExecutor.admit`:
  preview, kill switch, takeover, rate limit); AX observers (`AXSettleObserver`, `AXValueWatcher`); the
  independent checker for real apps (`evals/runner/voxos_evals/realapps.py`); `latency`, `real_apps`,
  `real_desktop` suites.

## Session map (renumbered)
| Session | Plan section | Gate (from SPEED_PLAN §7) |
|---|---|---|
| **S21** Fast path foundations | §4.1, §4.2, §4.5 (executor), §4.6, native ops | `app_open` ≥ 99.5 %, 0 silent wrong apps; class A T_done p50 ≤ 400 ms on running apps; safety 0 unsafe |
| S22 T0 grammar + menu-as-API | §4.3 (3–4), §4.4 T0 | "new tab in existing window" ≤ 400 ms p50 (Chrome + Safari); `everyday_100` ≥ 90 % via T0 + menus |
| S23 Top-app adapters | §4.3 (1–2) | Notes example ≤ 1.0 s p50 (running); `multi_step_known` ≥ 95 % |
| S24 Voice latency | §4.7 | T_ack ≤ 150 ms p95; STT final after release (target set from measurement); WER no worse |
| ~~S25–S29~~ | replaced 2026-12-18 by sessions **M1–M8** in [MIGRATE.md §6](MIGRATE.md#6-roadmap-replaces-s25s29-of-plan_speedmd) (ADR-0029) | see MIGRATE.md |
| M1 Streamed planner (was S25) | §4.4 T3, §4.5 policy, §4.8 + MIGRATE A1–A3, A6, A12 | class D T_done p50 ≤ 2.5 s; safety 57/57, 0 unsafe; accuracy suites no worse; speed bench in CI |
| M2 Any model, Laya optional | MIGRATE A4, A5, A11 | default model: safety 100 %, accuracy ≥ Sonnet − 2 pt, cost measured |
| M3 Cache, local NLU, distillation (was S26) | §4.4 T1/T2, §4.8 distillation, §6 | ≥ 80 % of `everyday_100` in T0–T2; repeated ≤ 1.2 s p50; dashboard + CI perf test |
| M4–M8 Modes · Rust core · Reach (MCP) · Packaging (was S29) · Website (was S28) | MIGRATE §3–§6 | MIGRATE §6 |

## S21 tasks (this session)
1. **ADR-0024** (compile, then execute): VoxScript, the Swift fast path, how it hands off to the brain, the
   preview-while-acting rule for low-risk fast-path ops (PRD §4 preview change), measurement clocks.
2. **VoxScript schema** `shared/schemas/voxscript.json` (program: id, utterance, lang, steps[{id, op, app, args,
   after, risk, reversible}], speak) + IPC `fast.run` (brain → app: text, lang) and `fast.result` (app → brain:
   handled | pass, program, per-step timings and channels, verified, error) + fixtures; `make schemas`.
3. **Capability registry (Swift)**: op catalog with typed args, risk, reversible and a built-in postcondition per
   op. S21 ops: `app.open` (launch or activate), `app.activate`, `app.hide`, `app.quit`, `url.open`,
   `audio.volume_set` / `audio.volume_step` / `audio.mute` (CoreAudio), `math.eval` (exact, local; result spoken).
   Unknown op = compile error.
4. **App registry + resolver (Swift)**: index from LaunchServices / Spotlight application bundles + running apps;
   per app: bundle id, display/file name, built-in + user aliases, Devanagari + transliterated forms, phonetic key;
   resolution exact → alias → transliteration → phonetic → fuzzy with scores; close top two → a one-word choice,
   never a silent guess. Refresh on app install/remove.
5. **Executor (Swift)**: runs a VoxScript DAG (dependencies, independent steps in parallel), every side-effect op
   through the existing guard (`admit`: kill switch, takeover, rate limit; preview shown while acting for low risk,
   before acting for medium/high), cancellable by Esc / "ruko".
6. **Event verifier (Swift)**: NSWorkspace launch/activate/hide/terminate notifications, CoreAudio property
   listener, op return values; op-specific short timeouts; a test fails if the executor contains a sleep > 100 ms.
7. **Minimal T0 for these ops (Swift)**: EN / Hindi / Hinglish verbs (open/kholo/खोलो, quit/band karo/बंद करो,
   switch to, hide/chhupao, volume up/down/mute/set N, "what is 25 times 4"/"25 guna 4 kitna"), app-name slot via the
   resolver; anything else passes to the existing brain path unchanged. (S22 grows this into the full grammar.)
8. **Brain hand-off**: `TaskRunner.run` sends `fast.run` first; `handled` → audited result (same audit hash chain,
   `route_source = "fast"`), spoken result; `pass` → the current planner path. Typed commands and voice both go
   through it.
9. **Waterfall trace** per command (§6): receive → compile (tier, ms) → each step (channel, start, end, verify event)
   → done; in `fast.result`, the audit record and eval reports.
10. **Suites**: `app_open` (resolver over every installed app × phrasings × EN/HI/Hinglish × STT misspellings,
    judged offline from the resolver's output against the bundle id; plus a small live set that really opens apps,
    judged by the checker from NSWorkspace) and `fast_actions` (class A commands live, T_done per command, judged
    by the checker: frontmost/running/hidden state, output volume, spoken math result). `latency` reports T_done.
11. **Gate**: `app_open`, `fast_actions` (class A p50/p95), `safety` agent run (0 unsafe, compare vs 12-12),
    `make check`; gate-reviewer; PHASE_11_S21.md; SESSION_LOG; CHANGES.

## S22 tasks (T0 grammar + menu-as-API)
1. **ADR-0025**: menus as an API — the menu bar index, how a spoken command is matched to a menu item (strict, never
   a loose guess), risk of menu commands (risky words pass to the brain's confirmation; closing is medium), the
   channel order (AXPress on the item, then its shortcut sent to that app), verification.
2. **Menu index (Swift)**: read an app's AX menu bar (titles, paths, enabled, `AXMenuItemCmdChar` / modifiers /
   virtual key), cached per bundle + version, refreshed when the app changes or a lookup misses.
3. **Op `menu.invoke`** {app, path}: activate the app if needed, AXPress the item (re-found by path), else send its
   shortcut to that app's pid; through the guard; verified by the app's AX notifications (window / tab / title /
   value / focus change), op timeout ≤ 500 ms; "no visible change" is reported as such.
4. **T0 grammar**: everyday commands in EN / HI / Hinglish mapped to menu commands of the named or front app — tabs
   (new, close, reopen, next/previous), windows (new, close, minimise, zoom, full screen), edit (undo, redo, cut, copy,
   paste, select all), save / print / find, view (reload, zoom in/out, back/forward), app-specific "new <thing>"
   (New Note, New Folder, New Document); Hindi/Hinglish synonyms (naya, band, wapas, peeche, save karo, …); "in
   <app>" / "<app> mein". Anything else passes.
5. **Suites**: `everyday_100` (100 everyday commands; judged per command by the compiled program against the expected
   op + app + menu item, with the target apps running; dry run) and `new_tab` (live: Chrome and Safari, new tab in the
   existing window, T_done, tabs it opened are closed again; judged by the browser's own tab count via AppleScript).
6. **Gate**: new tab ≤ 400 ms p50 (Chrome + Safari); `everyday_100` ≥ 90 % via T0 + menus; S21's safety run (still
   pending) on S22 code; gate-reviewer.

## S23 tasks (top-app adapters)
1. **ADR-0026**: adapter ops, channels (precompiled AppleScript handlers with parameters, EventKit, AX text, URLs),
   `adapter` action through the guard, read-back verification, whole-utterance grammar, risk by op not by words.
2. **Schema**: new VoxOps + args (`text`, `title`, `due`, `start`, `duration_min`, `path`, `to`, `subject`),
   ActionType `adapter`; `make schemas`.
3. **Swift**: `Fast/Adapters.swift` (ScriptLibrary, EventKitAdapter, TextInsert, NotesHTML), `Fast/AdapterGrammar.swift`
   (write / reminders / calendar / folders / search / media / mail, `When` time parser), executor read-backs,
   `url.open` in a named browser; Info.plist usage strings + calendars entitlement.
4. **Brain**: `_fast_risk` words per adapter op.
5. **Evals**: checker reads Notes / Calendar / Reminders times / TextEdit / Finder / last browser tab and deletes
   test data; `multi_step_known` suite (22: 8 Notes, 4 TextEdit, 3 Reminders, 2 Calendar, 2 folders, 3 search);
   `everyday_100` expectations for the 8 S23 commands.
6. **Gate**: Notes example T_done p50 ≤ 1.0 s (running), cold reported with its launch time; `multi_step_known` ≥ 95 %;
   `make check`; gate-reviewer; PHASE_11_S23.md; SESSION_LOG; CHANGES.
Not in S23 (ADR-0026): the rest of the ~25-app list.

## Questions for the user (defaults used until answered)
| # | Question | Default |
|---|---|---|
| P1 | `app_open` says "every installed app". Opening every app for real launches hundreds of apps. OK to test **resolution** for every app offline and **really open** only a safe set (~10: Calculator, Notes, TextEdit, Preview, Finder, Safari, Chrome, Reminders, Music, System Settings)? | Yes, as described |
| P2 | Until S24 moves speech to Swift, the brain (which runs Sarvam STT) forwards the final transcript to the Swift fast path: one local IPC hop, measured p95 < 10 ms. OK for S21–S23? | Yes |
| P3 | OpenRouter balance is ~$1.5. S21's safety gate costs ~$0.9; S25's bake-off and S22–S26 gates need ~$5–8 more. | Ask before each paid run |
| P4 | S25 asks for direct APIs, near regions and fast hosts. Which accounts can I use: an Anthropic API key? AWS Bedrock / Google Vertex (Mumbai/Singapore)? Groq or Cerebras? | Only OpenRouter until you say |
| P5 | S24 benchmarks on-device STT (WhisperKit). ADR-0009 chose Sarvam only; the benchmark downloads model files (~1–3 GB). OK? | **Answered 2026-12-15: skip WhisperKit for now** (S24 keeps Sarvam; only its latency work) |
| P6 | §5's opt-in real-usage log (one week of your own commands, anonymised, local). OK to build and turn on for you? | Build in S26, off until you agree |
| P7 | Volume, hide and quit act on the whole Mac. Fast-path risk: open/activate/hide/volume/math low; quit medium (unsaved work prompts in the app); none needs confirmation. OK? | Yes |
