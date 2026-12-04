# ADR-0013: Console, Settings and Onboarding v1 — brain-served data, a settings registry, a string table, audits in the real app

- **Status:** Accepted (S10, 2026-12-05)
- **Deciders:** Claude (S9–S10 delegated by the user, who was away). Reviewable; all choices are reversible.

## Context
PRD §11.2 lists the Console sections (Home, Runs, Skills, Needs you, Memory, Settings) and Onboarding (flow A),
§14 asks for UI strings in English and Hindi, and the Phase 4 gate asks for an accessibility audit of VoxOS's own
UI and recorded runs of flows A, B, C, D, H, I. The brain owns tasks.db and config.toml (ADR-0004); skills (Phase
6), memory (Phase 8), recordings/replay (Phase 7) and the browser profile (Phase 5) don't exist yet; there is no
Local-only mode (ADR-0007). The screen was locked for most of S9–S10.

## Decision
1. **The Console asks the brain (typed IPC request/reply):** `runs.query` → `runs.result` (recent tasks,
   measured stats, one task's detail from its checkpoint), `config.get` / `config.set` → `config.result`,
   `providers.check` → `provider.status`. The app never opens the brain's files.
2. **Only measured numbers.** Home shows runs this week, verified success rate (done / ended), median time of done
   runs, items needing the user. "Hours saved" shows "Not measured yet" (PRD: no invented metrics).
3. **Settings is a registry, not a form per key.** The brain returns a flat list (`key, section, label, help,
   value, kind, choices, min, max, editable, restart`). Only keys in `console.SPECS` are shown or settable; changes
   are validated all-or-nothing (registry ranges + the pydantic model) before config.toml is written and the live
   `Config` is updated. Safety values are **read-only** in the app: §5.4 thresholds ("tuned only by evals"),
   preview time, speculative execution and wake word (off). Advanced values sit behind a toggle.
4. **Provider keys** typed in Onboarding/Settings go to the Keychain (`com.voxos.app`, accounts
   `openrouter_api_key`, `sarvam_api_key`); the brain still prefers env → `.env` → Keychain (ADR-0007). The check
   uses OpenRouter `GET /key` (free) and Sarvam key presence; it never loads Laya just to check.
5. **Onboarding:** 7 steps as the PRD lists, adapted: "Choose brain" offers Hybrid / Cloud and shows Local-only
   as unavailable (ADR-0007), with a hardware check (Apple silicon, macOS ≥ 14, RAM); "Providers" enters keys
   (no Ollama download); "Browser" explains it arrives with Phase 5 (skippable); "First command" runs a typed or
   spoken command. Shown once on first launch of the menu-bar app (not in `--attach-brain` modes) and from the
   menu.
6. **Hindi UI strings** in one Swift table (`L10n`), Settings › Interface language (default English). A test
   checks every key has both languages, Devanagari in the Hindi, and the same format arguments.
7. **Accessibility audit in the real app** (`VoxOS --a11y-audit`): SwiftUI builds its accessibility tree only for a
   real AX client, so an in-process test sees nothing. Every surface is put in a window and walked through the AX
   API from a background thread: every interactive element needs a label; keyboard focusability is judged only
   when System Settings › Keyboard navigation is on (otherwise macOS gives no button focus, system ones included).
   Scroll-bar parts are skipped (VoiceOver announces the scroll bar).
8. **Flow recordings without a screen:** `--attach-brain --face-only --face-record <dir>` + `VOXOS_FACE_SCRIPT` (a
   scripted user that answers through `FaceModel`, the cards' own code path); `tests/test_flows_live.py` drives
   the real brain against the test suite's fake target app with a scripted planner. Frames are rendered from the
   live face model (not screen captures). This is evidence of the face's behaviour on real brain traffic only;
   screen recordings of the flows on real apps stay a gate item for the user.
9. **Bug fix:** `BrainServer.request` meant to use the most recent connection but iterated a `set`; connections
   are now insertion-ordered (regression test).

## Consequences
- Settings can never loosen §5.4 thresholds, the preview, or the off-by-default flags from the UI.
- Run replay, skills, memory and the Chrome profile show honest "arrives with Phase N" states.
- The Phase 4 gate's "recorded runs" item is only partly met until someone records the flows on an unlocked Mac.
