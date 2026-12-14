# Architecture Decision Records

Every deviation from docs/PRD.md is recorded here (CLAUDE.md rule). Format: context → decision → consequences.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-swiftpm-single-package.md) | One SwiftPM package + script-built app bundle instead of an Xcode project | Accepted (S1) |
| [0002](0002-schema-codegen.md) | Schema codegen: datamodel-codegen + quicktype, with a hand-written `JSONValue` | Accepted (S1) |
| [0003](0003-ipc-handshake.md) | Brain is the WebSocket server; token passed on stdin | Accepted (S1) |
| [0004](0004-config-owned-by-brain.md) | config.toml is owned by the brain | Accepted (S1) |
| [0005](0005-perception-v1.md) | Perception v1: lexical + spatial scoring until embeddings, rank order, schema additions, `--attach-brain` | Accepted (S3) |
| [0006](0006-hands-and-guard-v1.md) | Hands and guard v1: locate + path-derived ids, app-enforced guards, no implicit frontmost app, text/press ladders, live-input eval harness | Accepted (S4) |
| [0007](0007-cloud-providers-openrouter.md) | Cloud providers via OpenRouter (Sonnet 5.5, Jev Router), Laya local, no Ollama / Local-only, keys in `.env` | Accepted (S5) |
| [0008](0008-brain-core-v1.md) | Brain core v1: per-screen planning, `screen_changed`, rule + planner routing, Laya intent/risk in shadow mode, second opinion for §5.4, reversible PII placeholders | Accepted (S6) |
| [0009](0009-voice-v1.md) | Voice v1: Sarvam only (no WhisperKit, no offline item), push-to-talk pauses a run, manual endpointing, hi-IN codemix default, energy VAD, synthetic fixtures | Accepted (S7) |
| [0010](0010-hands-free-voice.md) | Hands-free voice during runs: local VAD hold + Sarvam words, spoken answers, read-back, audio executor | Accepted (S8) |
| [0011](0011-spoken-multi-request-confirmation.md) | Spoken commands heard as several unrelated requests are confirmed before acting (`PlanReply.requests`, `ConfirmRequest.kind`) | Accepted (S8) |
| [0012](0012-face-v1.md) | Face v1: app-derived Pulse, Core Animation overlays, `command.text` / `run.control` / `request.closed`, richer `task.update`, guard ignores input on VoxOS's own windows | Accepted (S9) |
| [0013](0013-console-settings-onboarding.md) | Console, Settings, Onboarding v1: brain-served data (`runs.query`, `config.get/set`, `providers.check`), settings registry with read-only safety values, L10n table, a11y audit and flow recorder in the real app | Accepted (S10) |
| [0014](0014-browser-tier-t3.md) | Browser tier (T3) v1: CDP from the brain guarded by the app (`act.authorize`), VoxOS Chrome profile, `Senses` routing, DOM perception in AX vocabulary, off-screen targets revealed before acting | Accepted (S11) |
| [0015](0015-vision-tier-t4-escalation.md) | Vision tier (T4) v1 and escalation: one-window ScreenCaptureKit captures + Apple Vision OCR in the app, point targets checked by AX hit test and pixels, OCR before the VLM (Cloud mode only by default), one tier at a time with an audited tier record, per-app preference that never skips | Accepted (S12) |
| [0016](0016-skills-teach-replay-v1.md) | Skills v1: teach recorder in the app (input monitors + AX value changes, live AX hit chain), narration from push-to-talk, deterministic compiler, review card, watch-mode validation, JSON skill store, replay through the action loop as T1 | Accepted (S13) |
| [0017](0017-self-healing-versions-batch.md) | Skills v2: self-healing by a deterministic proposer confirmed by the planner model + the second opinion (or the user; Laya in shadow, measured wrong), healed risk re-assessed, healed fingerprints substituted skill-wide, Thompson-sampled versions with suspension and rollback, command → skill with vault-redacted parameter filling, batch mode from CSV/XLSX with parking and per-row checkpoints, `ax_ids: renamed` on the bench | Accepted (S14) |
| [0018](0018-trust-audit-v1.md) | Trust and audit v1: one PII redaction spec for Swift and Python held to shared fixtures (Devanagari digits, UPI, timestamp-safe accounts), hash-chained append-only audit log with anchor + head, on-screen text neutralised/scanned with a task-loop confirmation backstop, data controls (`privacy.*`, secure deletes) and retention | Accepted (S15) |
| [0019](0019-run-recorder-replay.md) | Run recorder and replay player: the brain asks (`record.control`), the app records the run's display with its overlays (own windows excluded) into H.264 with a wall-clock first-frame time, blank while secure input is on or a handoff runs, SHA-256 in the audit log; opt-in for runs, on for batches, 14-day retention; Console replay synced to the audit timeline; sync measured against bench event times | Accepted (S16) |
| [0020](0020-memory-labels-calibration.md) | Memory and learning v1 (Phase 8a): memory store learned from confirmed choices (2 picks, ties never learned) + entity matching into the planner's `<memory>`, decision log v2 with the executed option, hindsight labels (user > outcome > later success), free bench labels from scripted runs, calibration chosen by cross-validation over commands with a bootstrap on held-out commands, nothing installed before shadow + promotion (8b) | Accepted (S17) |
