# VoxOS — Build plan

Source of truth: [PRD.md](PRD.md). This file is my reading of it, the session-by-session breakdown, risks, and open questions. Progress per session is logged in [sessions/SESSION_LOG.md](sessions/SESSION_LOG.md).

## Reading of the PRD
- **Product:** a macOS voice operator (Hindi / English / Hinglish) that plans a spoken command, executes it in apps and websites, **proves every step** with a postcondition read from fresh screen state, asks before anything risky, and compiles taught tasks into self-healing skills.
- **Architecture:** two processes. A native Swift app (ear, eyes, hands, face, guard) **senses and executes**. A Python brain (loops, router/planner/gates/verifier, providers, skills, trust, memory, learning) **decides**. They talk over a token-authenticated localhost WebSocket with JSON-Schema-defined messages (generated types on both sides). The protocol is in [IPC.md](IPC.md).
- **Non-negotiables:** safety > accuracy > recoverability > speed > polish. Deterministic paths before models; vision is the last resort. Conservative thresholds. Speculative execution and wake word ship off. Secrets only in the Keychain. Nothing leaves the Mac in Local-only mode. No invented metrics, ever.
- **Process:** one phase at a time, each closed by a gate with real results in `docs/phase-reports/PHASE_N.md`; deviations as ADRs; `make check` before every commit.

## Sessions
A "session" is one unit of work reported to the user. Large phases are split so each session ends at a verifiable checkpoint.

| Session | Scope | Gate / exit criteria |
|---|---|---|
| **S1** | Phase 0: monorepo, schemas + codegen, IPC, supervisor, config, Keychain, logging/OTel, menu bar shell, permissions panel, CI, PLAN/DEPENDENCIES | Phase 0 gate |
| S2 | Phase 1a: eval harness skeleton, bench-native app, bench-web (Vite mock Returns Portal), suite format + runner + report generator, decision-log table | harness runs a trivial suite end to end |
| S3 | Phase 1b: AX reader (Electron/Chromium unlock, own-window exclusion), pruning, fingerprints, state hash, AXObserver settle | perception unit tests on bench-native |
| S4 | Phase 1c: T0 + T2 actions, safe paste, secure-field guard, preview-before-act, kill switch, takeover detection, rate limit; verifier with all deterministic postconditions; `core_actions` (≥60) with scripted plans | **Phase 1 gate** |
| S5 | Phase 2a: provider protocols; OpenRouter planner/VLM (Sonnet 5.5), Laya selector, Jev Router second opinion (ADR-0007: no Ollama, no Local-only, embeddings deferred, keys in `.env`) | provider contract tests ✔ |
| S6 | Phase 2b: normalizer, router, planner validation, risk/done gates, L1/L2 loops, task state + checkpoints, budgets, modes + degradation; `multi_step` + `safety` suites | **Phase 2 gate** |
| S7 | Phase 3a: Sarvam STT (realtime + REST) + Bulbul TTS, L0 voice loop, control phrases, VoxEar (push-to-talk, mic, VAD, playback, earcons, barge-in, AVSpeech fallback), voice in `serve`, synthetic fixtures + WER (ADR-0009: Sarvam only, no WhisperKit) | voice end to end through the real app; WER table (synthetic) |
| S8 | Phase 3b: voice yes/no confirmations + read-back, hands-free control phrases during runs (+ "ruko" latency test), `hinglish_commands` (≥ 40, audio + text) with an audio executor, human recording tool | **Phase 3 gate** (provisional until human recordings) |
| S9 | Phase 4a: design tokens + fonts, Pulse (7 states, Core Animation), target preview, voice bar, Mission Control, trust cards, menu bar; brain face signals (`command.text`, `run.control`, `request.closed`, richer `task.update`) (ADR-0012) | focus test, Pulse fps + idle CPU measured in the real app |
| S10 | Phase 4b: Console (Home, Runs, Skills, Needs you, Memory, Settings), Onboarding (flow A), Settings via the brain's config, Hindi UI strings, accessibility audit, flow recordings (ADR-0013) | **Phase 4 gate** ✅ (passed 2026-12-08 on the real bench) |
| S11 | Phase 5a: VoxOS Chrome profile + CDP (T3) guarded by the app (`act.authorize`), DOM perception/actions in AX vocabulary, `Senses` routing, `web_actions` suite (ADR-0014) | `web_actions` scripted ✔ (60/60) |
| S12 | Phase 5b: ScreenCaptureKit + OCR + VLM grounding (T4), no-label bench view, escalation policy + per-app tier preference, web cases in `safety` (ADR-0015) | **Phase 5 gate** ✅ (passed 2026-12-08) |
| S13 | Phase 6a: teach recorder in the app (input monitors + AX value changes, live AX hit chain), compiler, review card, watch-mode validation, skill store, replay (T1), `teach_replay` suite with a demonstrator (ADR-0016) | `teach_replay` 10/10 ✔ |
| S14 | Phase 6b: self-healing (proposer + planner model + second opinion, Laya in shadow), versions, rollback, bandits + suspension, command → skill invocation, batch mode (CSV/XLSX, mapping, parking, output file), `self_heal` + `batch` suites, replay vs first-plan latency (ADR-0017) | **Phase 6 gate** ✅ (passed 2026-12-12) |
| S15 | Phase 7a: one PII redaction spec for Swift + Python held to shared fixtures, hash-chained audit log (tasks, skills, batches; `audit verify`), on-screen text as data (neutralise, scan, confirmation backstop), data controls (`privacy.*`, Settings > Privacy & data, secure deletes) + retention, `safety` → 57 cases (ADR-0018) | redaction fixtures 100 % (both languages), `safety` agent run 0 unsafe, chain verified after every case |
| S16 | Phase 7b: run recorder (ScreenCaptureKit, opt-in, on for batches, retention, secure input blanked) + replay player synced to the audit timeline, replay sync check against bench event times (ADR-0019) | **Phase 7 gate** |
| S17 | Phase 8a: memory store + entity matching (learned from confirmed choices, Console > Memory), decision log v2 (executed option), hindsight labeler, bench label collection, calibration job (cross-validated, bootstrap) (ADR-0020) | labels + calibration report (gate criterion 1 measured: not met yet) |
| S18 | Phase 8b: Laya fine-tune job (manual trigger), shadow mode, promotion gate, rollback; candidate question wording; calibration re-run with live labels from the shadow + promoted `safety` runs (~$1.8 approved) | **Phase 8 gate** |
| S19 | Phase 11a (fast path, ADR-0022; started before Phase 8b closed, by the user's choice): measure every stage, latency + real_apps suites (independent checker), waste removal (shadow calls off the critical path, one view perceive, locate once, parallel checks, warm client), event-driven verification (`perceive.wait`), false-"done" fix | Calculator command ≤ ~12 s; `voxos-eval compare` on safety + core_actions: no regression, 0 unsafe |
| S20 | Phase 11b (re-planned after the user's manual test, ADR-0023): desktop basics — windowless apps are a valid screen, `quit_app` / `close_window` / `minimize_window`, `open` re-opens windows, tasks follow the app they open, previous command as context, fewer needless confirmations (multi-request read-back only when risky, injection false alarms on page titles), `real_desktop` suite | `real_desktop` passes (independent checker); `safety` 0 unsafe, no gated metric lowered |
| S21 | Phase 11c: Tier 0 — grammar + adapters with no model call for the desktop basics and simple app commands (open/quit/close/switch, tabs, calculator, reminders), event-driven checks (`perceive.wait`) (ADR-0024) | T0 p50 ≤ 1.0 s / p95 ≤ 2.0 s on `latency` + `real_desktop` T0 cases; safety unchanged |
| S22 | Phase 11d: Tier 1 one-shot program (Haiku 5.5, one call) + app maps, plan cache, prefetch on push-to-talk, Phase 11 gate, demo recording | **Phase 11 gate** |
| S23 | Phase 8b close (shadow + promoted `safety` runs, re-run after the fast path) | **Phase 8 gate** |
| S24 | Phase 9: website | **Phase 9 gate** |
| S25 | Phase 10: packaging, signing, notarization, Sparkle, full verification report | **Phase 10 gate** + `VERIFICATION_REPORT.md` |

## Risks (and mitigation)
1. ~~**No stable code-signing identity on this Mac.**~~ **Resolved before S3:** the user created a self-signed "VoxOS Dev" certificate; `build_app.sh` uses it automatically and the designated requirement is stable.
2. **Tests that need TCC permissions can't run in CI** (GitHub macOS runners can't grant Accessibility). *Mitigation:* CI runs unit and IPC tests only; AX/eval suites run locally and their results go in the phase reports.
3. **Laya** (package, checkpoints, API) is unverified, and its over-confidence before calibration is documented. *Mitigation:* verify in S5; conservative thresholds plus a second LLM opinion until Phase 8.
4. **Sarvam realtime STT API and Hinglish WER** are unknown until measured. *Mitigation:* WhisperKit local path in parallel; default chosen by measured WER.
5. ~~**Local-only quality on 24 GB RAM.**~~ **Dropped in S5:** no Local-only mode (ADR-0007). New risk: planning depends on OpenRouter availability and credit; a cloud failure stops the task safely.
6. **Audio fixtures need ≥3 human speakers** (≥150 utterances). I can't record these. *Mitigation:* build the recording tool and the WER pipeline; the user supplies the recordings.
7. **Scope.** 10 phases and 60 features. *Mitigation:* strict gates, small sessions, no speculative features.

## Open questions (PRD §15 "ask" items) — defaults in use until answered
| # | Question | Default used |
|---|---|---|
| Q1 | Do you have an Apple Developer account (Developer ID signing + notarization)? | Ad-hoc / self-signed dev builds; notarization deferred to Phase 10 |
| Q2 | Confirm API access to Sarvam and Anthropic (and Jev, if wanted). | **Answered 2026-12-03/04:** Sonnet 5.5 + Jev (Jev Router) via **OpenRouter** (one key); **Sarvam direct** (own key). Cloud only: no Ollama, no Local-only mode. Keys in `.env`. ADR-0007. |
| Q3 | Website: waitlist or public download at launch? | Waitlist |
| Q4 | Keep the name "VoxOS" (other products use "Voxos")? | Keep, pending your answer |
