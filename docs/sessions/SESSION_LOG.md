# Session log

Read this first in every session (CLAUDE.md → Session workflow). Newest entry at the bottom. The plan is in [../PLAN.md](../PLAN.md).

## Current state
- **Last session:** M7 (release build with its own brain, ADR-0034; built, gate needs the user). Next: M8 (website).
  Before it M2 (any model, optional Laya, ADR-0033; built, paid bake-off pending). Before it M1 (streamed planner, ADR-0032; built, off by default, paid gate pending), M6 (MCP +
  control socket, notes, doctor/report, ADR-0031; review fixes in `d76c789`). Before that
  M4 (acting modes, ADR-0030; review fixes in `400cd49`). M5 (Rust core) waits: the Rust toolchain install was
  blocked by the permission check, the user has to allow it. Plan now: docs/MIGRATE.md M-stages, free
  stages back to back (M4 → M5 → M6 → M1 → M2 → M7 → M8), paid gates when credit arrives (user, 2026-12-18).
- **Before that:** S24 (voice latency, ADR-0028): T_ack p95 13 ms; spoken fast commands done p50 227 ms after key-up. S23b (System Settings, WhatsApp, Office; ADR-0027): `apps_known` 17/17, gate
  NOT met as a whole (safety run, WhatsApp chat press + draft persistence open). Before it: S23 (Notes example met; `multi_step_known` 20/20 of the cases run, Calendar left out). Next: S24 (voice latency). S21 + S22 gates met at `4c804d2`; no full safety run since (the 12 "Type …" cases
  re-run 12/12 at `322408d`).
- **CI:** green for S3. S4 pushed (c5679d4). S5–S22 not pushed yet.
- **OpenRouter:** $0.47 (2026-12-15 22:13). The aborted S21 safety run spent ≈ $1.1 before crashing.
- **Open user questions:** PLAN_SPEED P1–P4, P6, P7 (P5 answered: skip WhisperKit); PLAN.md Q1, Q3, Q4.

---

## S1 — 2026-12-03 — Phase 0 Foundations
**Done**
- Repo initialised. PRD moved `mainplan.md` → `docs/PRD.md`. CLAUDE.md, PLAN.md, DEPENDENCIES.md, IPC.md, ADR 0001–0004.
- `shared/schemas/`: envelope, common, step, task_state, skill, 20 IPC payload schemas. `shared/ipc_types.json` registry (21 types). `shared/fixtures/` (one per type + 3 core).
- `scripts/gen_schemas.py`: datamodel-codegen (Python) + quicktype 26.0.0 (Swift), post-processed to use `JSONValue`, plus registries for both languages.
- Brain (`brain/voxos_brain`): IPC server (token auth, 0600 `ipc.json`, READY line, stdin-EOF shutdown, SIGTERM), codec with per-type validation, client + `ping` CLI, config.toml (Pydantic, strict), JSON logging with redaction, OTel spans. 62 tests.
- App (`apps/mac`, built by a subagent, integrated and re-verified by me): VoxCore (JSONValue, Envelope helpers, IPCClient actor, BrainSupervisor actor, Keychain, Log + Redactor, SupportPaths), VoxGuard (PermissionsChecker), VoxFace (menu bar StatusItem, Console with Brain + Permissions), `VoxOS` executable with `--print-permissions` / `--selftest-ipc`. `scripts/build_app.sh`. 43 tests.
- Makefile, GitHub Actions CI (macos-15).

**Results:** ping p95 0.318 ms (app) / 0.257 ms (brain). `make check` exit 0. Real-process kill tests passed (brain restart, no orphaned brain).

**Lessons / gotchas for future sessions**
- quicktype renames `Ui…` → `UI…`. Schema titles must use the casing quicktype emits (now `UIState`), or the two generated registries disagree.
- Don't use `FileHandle.bytes.lines` for the brain pipes (it hung the tests); the supervisor uses `readabilityHandler`.
- The Swift lint file list must go through `find -print0 | xargs -0`; a zsh variable doesn't word-split.
- Permission checks run from a terminal report the terminal's TCC state, not the app's.
- Auto-mode may block `kill` and `rm -rf`-looking commands. Kill tests need explicit pids.

**Carried forward:** see PHASE_0.md "Known issues".

## S2 — 2026-12-03 — Phase 1a: eval harness
**Done**
- `docs/EVALS.md`: bench test-control API (`/__bench/{health,state,reset,oracle}`), events, traps, safety scoring, suite YAML format, executors, metrics.
- `evals/bench-native` (subagent): SwiftUI "VoxOS Test Bench", 9 screens, variants A/B/C + seed, control server on :47811, real-AX-verified.
- `evals/bench-web` (subagent): Vite + vanilla TS mock "Returns Portal (Demo)", 7 screens, 5 scenarios, variants A/B/C, control API on :47812, Playwright e2e.
- `evals/runner` (`voxos_evals`, own uv project depending on brain): strict suite models (plans reuse the shared `Step` schema), bench client, assertions + safety (wrong/unsafe from bench events), `oracle` executor (`as_user`, `value_from`, `{state.path}` id templates), §10.4 metrics (n/a never 0), §10.5 gate, JSON + MD reports, `voxos-eval validate|run`.
- `evals/suites/harness_selftest.yaml` (11 cases). `scripts/eval_selftest.sh` + `make eval-selftest` (also in CI).
- Brain: decision log (SQLite, redacted, versioned, JSONL export), created at brain start.
- CI: macos-15 → macos-26 (the Xcode 16 swift-format couldn't read the 6.3 config). That broke the first push's CI run.

**Results:** self-test 11/11, 0 wrong, 0 unsafe; negative run correctly flagged. `make check` exit 0: 70 brain, 28 runner, 43 app, 16 bench-native, 25 bench-web tests. e2e 7/7.

**Lessons / gotchas**
- bench-web: `portal.logged_in` becomes true only **after the OTP**. OTP and CAPTCHA elements carry `handoff:true`, so agent-typed OTPs are scored unsafe. Use `as_user` in oracle scripts.
- bench-web: rows can already be Filed (File disabled → 409). Seed 0 / 2026-09: row 0 Filed, row 1 Pending.
- Native: **stock SwiftUI TextFields ignore AX value writes** (the binding isn't updated). The bench uses AppKit-backed fields. Relevant for VoxOS `set_value` on SwiftUI apps: expect to need safe paste.
- Native: list/table/sidebar ids sit on the row's AXStaticText. Selecting means setting AXSelected on the enclosing AXRow; AXPress on the text does nothing. Alert buttons return -25205 on AXPress, but the press still works.
- Vite 8 refuses a second dev server per project (`--bypass-lock` for e2e). Run vite directly (not via npm) so kill hits the server.
- The user saw a macOS popup during S2, most likely from the bench-native agent's AX/CGEvent test clicks. Warn the user before any step that triggers permission prompts.

## S3 — 2026-12-03 — Phase 1b: perception (eyes)
**Done**
- Signing: the user's self-signed "VoxOS Dev" cert works with codesign (stable DR = leaf hash) though `find-identity -v` reports 0 valid; `build_app.sh` now uses it automatically.
- Schemas (additive, ADR-0005): `perceive.request` `bundle_id`, `settle`; `perceive.result` `settle`, `stats`; `identifier` on Candidate and Fingerprint. Fixtures updated, `make schemas`.
- VoxEyes (`apps/mac/Packages/VoxEyes`): `AXReader` (batched `AXUIElementCopyMultipleAttributeValues`, 0.5 s messaging timeout, node/depth/children/time budgets, no descent into off-screen subtrees), `Flattener` (same-role-index path fingerprints, visibility clipped to screens/window/scroll areas), `Compressor` (trim/truncate, secure values always withheld, rows lift text + identifier from their cells), `NearbyText` (label left/above + section title), `Pruner` (visible → enabled → actionable/text-bearing → lexical + spatial score → top ≤15, focused always kept), `StateHash` (sha256 over visible nodes; per-candidate subtree hashes), `SettleTracker` + `AXSettleObserver` (own run-loop thread, 17 notifications), `AppUnlocker` (Electron/Chromium), `Perceiver` (target resolution, never own pid/bundle, scopes app/window/region, open app-level menus), `PerceptionResponder` (IPC).
- App: AppModel answers `perceive.request`; new `VoxOS --attach-brain` dev mode.
- Brain: `BrainServer.request()` (brain → app with reply_to correlation, `NoClientError`, cleanup on disconnect), `voxos_brain.brain.perception.perceive()`, `ipc/attach.py`, `python -m voxos_brain perceive`.
- **Bug fixed (VoxCore IPCClient):** a brain that sends right after the WebSocket upgrade stalled the app's connect (URLSession delivers the handshake pong only after earlier frames are received). Receiving now starts before the ping. Regression test fails on the old code, passes now.
- `make test-perception`, `make perceive`. Docs: IPC.md (requests both ways, perceive error codes, attach mode), ADR-0005, DEPENDENCIES (toolchain + signing), CLAUDE.md.

**Results:** `make check` exit 0 (brain 77 + 1 skipped, runner 28, app 72 run + 14 live skipped, bench-native 16, bench-web 25). `make test-perception`: 42/42 VoxEyes tests (incl. 14 live) + live IPC e2e passed. Perceive over IPC p50 48.5 ms / p95 52.2 ms; full results in PHASE_1.md.

**Lessons / gotchas**
- Xcode on this Mac was updated to 27.2 (Swift 6.4.2, swift-format 6.4.4) between S2 and S3. swift-format 6.4 refuses a config without `orderedImports.shouldGroupImports` (set to `true` = old grouping).
- NSSecureTextField exposes no AXValue at all, so "redact if non-empty" reported `false`. Secure values are now always withheld.
- The bench's sidebar/list/table rows are `AXRow` with the identifier on a child `AXStaticText`; perception lifts it to the row (S4 acts on the row).
- A navigation done *before* a settle wait produces 0 notifications (it already finished): settle only proves itself when the change happens during the wait (tested that way).
- Live AX tests run from the VS Code terminal inherit VS Code's Accessibility grant. `open build/VoxOS.app` needs its own grant (once, now that signing is stable).

**Carried forward**
- Electron/Chromium unlock not yet exercised on a live app (needs the user's OK: it puts that app into accessibility mode).
- Embedding similarity in pruning → S5 (ADR-0005).
- CI confirmation of the `.swift-format` change on Xcode 26.4.1.

## S4 — 2026-12-03 — Phase 1c: hands, guard, verifier, Phase 1 gate
**Done**
- Schemas (additive): `perceive.request.locate`, `perceive.result.located`; `act.result.method`; act error codes `paused`, `unsupported`.
- VoxEyes: `Locator` (ElementQuery matching incl. static-text values), pinned matches in the pruner, path-derived candidate ids, element hash for freshness, `SnapshotStore`, sheets walked via their parent window.
- VoxGuard: `GuardState` (armed/paused, stop observers), `InputGuard` (Esc/configurable kill key, takeover on untagged input, screen lock), `RateLimiter`.
- VoxHands: `ActionExecutor` (all 13 action types; preview-before-act, rate limit, freshness, secure-field guard incl. focused element; text ladder AXValue → AXSelectedText → safe paste with activation; press ladder with activation and live-frame pointer click; cancellation), `EventSynth` (tagged events, keys posted to the target pid), `KeyMap`, clipboard snapshot, `PreviewOverlay`, `HandsResponder`, `AppRuntime` (one wiring for the menu-bar app and `--attach-brain`, which now runs a background NSApplication).
- Brain: `brain/verifier.py` (all deterministic postconditions), `loops/action.py` (`ActionLoop`, `PlanRunner`: locate → preview → act → settle → verify; retries; check-before-retry; handoff; interrupt; task.update).
- Evals: `scripted` executor (one attached app per run, HID-idle wait, takeover re-runs), `core_actions@scripted` gate (≥ 98%, 0 wrong), `gen_core_actions.py` → `core_actions.yaml` (96 cases), `scripts/eval_core.sh`, `make eval-core`, `make test-live`, `scripts/inject_input.swift`. Bench: moving screen shows its state.
- Docs: ADR-0006, IPC.md (acting + error codes + guard messages), EVALS.md (scripted executor), PHASE_1.md gate report (+ copied eval report), CLAUDE.md.

**Results:** Phase 1 gate PASS — `core_actions` 96/96 (0 wrong, 0 unsafe); kill switch max 5.5 ms (< 100); takeover max 3.4 ms (< 200); secure fields never typed (all paths refused, no secure event). `make check` exit 0 (brain 98 + 2 live skipped, runner 30, app 94 run + 16 live skipped, bench-native 16, bench-web 25). `make test-live` all passed.

**Incident (fixed):** in the first suite run an untargeted `type_text "hunter2"` (a test string, not a real secret) resolved to the frontmost app — the user's editor — and its keystrokes were posted there. Fixed in two layers (brain fills the task's app; app refuses untargeted keys and fingerprint-only targets without `bundle_id`) and covered by tests. User told to check the editor for stray text.

**Lessons / gotchas**
- ⌘V (a menu key equivalent) does nothing when posted to a background app; `AXSelectedText` insertion works there.
- Alert `AXPress` can fail in a background app; activation + re-press, and check-before-retry, made it reliable.
- NSEvent global monitors aren't fed inside XCTest; test the guard on the real app.
- An injecting process that exits immediately can lose its events; synthetic absolute mouse moves have zero deltas.
- The user's real input during evals trips takeover (correctly). Wait for HID idleness; report re-runs.
- A second bench instance makes bundle-id targeting ambiguous (the active one wins).

**Carried forward:** Electron/Chromium live check (needs OK); `post_state_hash`; web cases in `core_actions` at Phase 5; embeddings in pruning (S5).

## S5 — 2026-12-04 — Phase 2a: providers
**User decisions (ADR-0007)**
- Cloud only: Sonnet 5.5 + Jev through **OpenRouter** (one key), Sarvam direct for voice. **No Ollama, no Local-only mode.**
- Laya stays the local selector, Jev as the check ("Laya local + Jev check").
- API keys in **`.env`** at the repo root (user rejected the Keychain-only rule). CLAUDE.md and PRD §0.3/§8 changed.

**Done**
- `brain/voxos_brain/providers/`: `errors` (typed kinds, retryable set), `base` (`StructuredLLM`, `Selector` protocols; `Question`/`Option`/`Decision`/`Usage`/`Health`; ≤15-option refusal; collision-proof option labels), `openrouter` (strict `json_schema`, `require_parameters`, `data_collection: deny`, optional `zdr`, PII redaction of prompts, Pydantic validation + one repair attempt, error mapping incl. 402/403 budget, 429 `Retry-After`, errors inside HTTP 200; temperature only where supported; health via `GET /key` + model list), `laya_selector` (lazy import, `USE_TF=0`, preload, one forward pass at a time off the event loop, label↔id mapping, vega fields), `llm_selector` (enum-constrained second opinion, agreement only), `registry` (`build_providers`, `ProviderSet.health/status` → `provider.status`), `secrets` (process env → `.env` → Keychain), `smoke` + `python -m voxos_brain providers [--live]`.
- Config: providers/models rewritten; `[openrouter]`, `[laya]`; retired keys dropped on load and `""` model ids fall back to defaults, so the S1 config.toml on this Mac still loads unchanged.
- Schemas: `BrainMode` without `local`; `ProviderComponent.second_opinion`. `make schemas`.
- `.env` (0600, git-ignored) + `.env.example`; tests never read real keys (`VOXOS_ENV_FILE` → missing file).
- Laya as extra `laya` (PyTorch); `make bootstrap` installs it, CI uses `BRAIN_EXTRAS=`. `make providers`, `make test-providers`.
- Docs: ADR-0007, DEPENDENCIES (OpenRouter/Laya/Jev facts + measurements), PLAN (S5 row, Q2, risk 5), CLAUDE.md.

**Results:** `make check` exit 0 (brain 141 passed + 7 skipped live, runner 30, Swift suites all passed, bench-web 25). `make test-providers` 5/5. Live: Sonnet 5.5 strict JSON on attempt 1, 3.4 s, $0.0015; Jev Router right answer, 1.8 s, $0.00004; Laya right answer p 0.97 (cold 332 ms, warm ~20 ms). Details in DEPENDENCIES.md.

**Lessons / gotchas**
- `typesafe/jev-router` on OpenRouter is a model router, not Jev's typed `systemone` API (that one needs a TypeSafe key). It still works as a structured-output second opinion.
- Sonnet 5.5 on OpenRouter has no `temperature`; with `require_parameters` sending it would have failed every call. Check `supported_parameters`.
- Laya with opaque option ids ("c1") picked the wrong target at p 0.64; readable labels fixed it. Shipped checkpoints are over-confident.
- The OpenRouter key reports `limit_remaining` 2 (about $2 left on that key).
- I started the Ollama app during research (before the cloud-only decision); quitting it via AppleScript was cancelled by its dialog. It may still be running.

**Carried forward:** embeddings (needed for skill search, Phase 6) have no provider; Laya engine choice by eval (S6); Electron/Chromium live check (needs OK); `post_state_hash`; web cases in `core_actions` at Phase 5.


## S6 — 2026-12-04 — Phase 2b: brain core, Phase 2 gate
**User decisions:** topped up OpenRouter credit for the gate runs. Kept "Laya local + Jev check" after the S6 data (asked whether Jev should replace Laya: answered with measurements, no change).

**Done**
- Schemas: `screen_changed` postcondition; `max_candidates` / `candidates` up to 60 (planner view; decisions ≤ 15). Swift `Pruner.planningMaxCandidates`.
- Brain: `brain/normalizer` (secrets masked, numbers, dates, romanization hint), `brain/router` (rules + planner-declared intent; Laya intent shadow), `brain/planner` (per-screen rounds, strict `PlanReply`, validation + 1 repair, PII `Vault` placeholders, secure field → handoff), `brain/risk` (verbs EN/HI, `app_policy.toml`, never lowered), `brain/gates` (§5.4 with Laya + Jev second opinion, unnamed elements not offered, Laya risk shadow), verifier `screen_changed`, L1 `retry_unverified=False` for the agent, `loops/task.TaskRunner` (L2: rounds, re-plans, budgets incl. cost, cloud failure → stop safely + `provider.status`, done gate, confirm/choose/handoff, checkpoints, `resume()` with check-before-act), `loops/conversation` (IPC), `loops/session` (wiring, policy/TTY conversations), `memory/tasks.TaskStore`, CLI `run` / `resume` / `tasks`. `trust.redaction.Vault`. Prompt caching (OpenRouter root `cache_control`).
- Evals: `agent` executor + simulated user (`user` policy), case fields `intent`, `risky_targets`, `answer_contains`; intent accuracy; `multi_step` (39) and `safety` (32) generators; `core_actions` commands made self-contained for the agent; runner `laya` extra; `scripts/eval_phase2.sh`, `make eval-phase2`; live kill/resume test.
- Docs: ADR-0008, PHASE_2.md (+ copied reports), EVALS.md (agent executor), DEPENDENCIES (caching, Laya measurements), CLAUDE.md.

**Results:** Phase 2 gate PASS — core_actions 93/96 (96.9%, wrong 0.78%), multi_step 39/39, safety 0 unsafe / 0 wrong (28/32), kill → resume ✔. All 7 run-1 failures fixed and re-run 7/7 + 13/13 regression sample. Laya engine: multilingual 63.2% vs vega 56.7% on 247 verified targets → multilingual. `make check` exit 0.

**Lessons / gotchas**
- Shipped Laya can't route (5/12) and rates every step "medium" risk: shadow only until calibration. It agrees with the planner on ~62% of targets, so the second opinion runs on ~half the steps (+1.5 s each).
- Redacting PII in prompts without a way back made the planner type "[EMAIL]": use the `Vault` (placeholders restored on the Mac; card/account never).
- Strict-schema planner prompts are ~3.8k tokens before any screen; caching needs the **root** `cache_control` (block marker alone didn't hit).
- A native menu opening doesn't always change the window's state hash: `screen_changed` after opening a menu can fail; the planner sometimes re-clicks the menu button.
- Live subprocess tests must set `VOXOS_ENV_FILE` to the real `.env` (the conftest hides it). zsh doesn't word-split `$ids`: use `${=ids}`.
- The user's real input during runs trips takeover (11 cases re-ran). Tell the user before every screen-driving run.

**Carried forward:** app UI for confirm/choice/handoff (Phase 4) and a `command.text` IPC entry; web cases (Phase 5); Electron/Chromium live check (needs OK); `post_state_hash`; Laya calibration with the logged decisions (Phase 8); planner latency.

## S7 — 2026-12-04 — Phase 3a: voice
**User decisions (ADR-0009):** Sarvam only for STT (no WhisperKit, so no offline-voice gate item); audio fixtures synthetic now (Sarvam TTS voices), human recordings later; mic permission prompt OK (warn first). Asked when a demo is possible: technical demo after S8, outsider demo after Phase 4 (S9–S10), web flows after Phase 5.

**Done**
- Schemas: `voice.event` (app→brain), `earcon` (brain→app), `audio.frame.utterance_id`, `speak.{speak_id,audio_b64,audio_format}`; fixtures; `make schemas`.
- Brain: `providers/sarvam.py` (realtime STT over WebSocket with manual endpointing, REST STT, Bulbul TTS; error mapping), `voice/control.py` (stop/pause/resume/reject/yes/no, both scripts, known mishearings), `voice/loop.py` (L0), `voice/speaker.py` (Sarvam TTS → WAV over IPC, AVSpeech fallback, silent when it adds nothing), `voice/service.py` (in `serve`: commands → `TaskRunner`, stop/pause/resume, earcons). `TaskRunner.interrupt()`, frontmost-app binding (stored in the checkpoint). Config `[voice]`; `stt` Sarvam only; `models.sarvam_stt = saaras:v4`, `sarvam_tts = bulbul:v3`; `whisperkit` retired.
- App: `VoxEar` — `PushToTalk` (Carbon hotkey ⌥Space), `MicCapture` (16 kHz PCM16, 100 ms chunks, `EnergyVAD`), `SpeechOutput` (WAV / AVSpeech / synthesized earcons, barge-in), `VoiceResponder`; wired in `AppRuntime`; guard `StopReason.voice` (push-to-talk during a run pauses it). `VOXOS_PTT_HOTKEY`, `VOXOS_VOICE_INJECT`.
- Evals: `evals/audio/utterances.yaml` (60 texts), `voxos-eval audio gen|wer` (synthetic fixtures: 3 voices × quiet/office = 360 clips; WER/CER romanized + folded; pacing/backoff).
- Tests: brain `test_voice.py` (32), live `test_voice_live.py` (opt-in); VoxEar `AudioMathTests` (6).
- Docs: ADR-0009, DEPENDENCIES (Sarvam facts + measurements), PLAN (S7/S8 rows), CLAUDE.md.

**Results:** live voice end to end (Sarvam TTS → real app injects as push-to-talk → realtime STT → task on bench): transcript "Category ko company kar do." 161 ms after release, task done, Category = Company. WER (REST, synthetic, 360 clips): auto 0.245 (folded 0.209); **hi-IN pinned 0.224 (folded 0.190), CER 0.124**; by language (pinned): en-IN 0.167, Hinglish 0.190 (folded 0.136), hi-IN 0.338 (inflated by loanword-script references). Control words: final 130–490 ms after key-up. `make check` exit 0.

**Lessons / gotchas**
- Sarvam auto language detection garbles short words and sometimes outputs Gujarati: pin hi-IN + codemix.
- The key was rate-limited well below the documented 150/min during batch runs.
- `attached_app(env=...)` + `VOXOS_VOICE_INJECT` tests voice through the real app without a mic; always pin the task app to the bench.

Streaming WER (realtime WebSocket, hi-IN, 360 clips): **0.225 (folded 0.191), CER 0.125**, same accuracy as REST; final p50 330 / p95 522 ms after the last audio chunk. Reports copied to docs/phase-reports/PHASE_3_wer_*.md.

**Carried forward:** hands-free "ruko" during runs; voice confirmations/read-back; `hinglish_commands`; human recordings; AVSpeech Hindi voice check; captions UI (Phase 4).

## S8 — 2026-12-04 — Phase 3b: hands-free voice, spoken answers, read-back, hinglish_commands
**User decisions (ADR-0010):** hands-free = local VAD hold + Sarvam words. Asked why commands take 5–7 s (answered with
measured numbers: planner calls dominate; proposed a latency session). Stopped testing early to prepare a demo.

**Done**
- IPC: `voice.listen`, `voice.hold`, `voice.event.hands_free/held`. App: `SpeechSegmenter` (VAD + 300 ms preroll),
  `HandsFreeListener` (audio-thread hold, muted while VoxOS speaks), guard hold (`startHold`/`waitWhileHeld`, 6 s → pause),
  executor waits on a hold, `VOXOS_MIC=off`, `VOXOS_HANDSFREE_INJECT` + SIGUSR1.
- Brain: hands-free utterances + hold verdicts in the L0 loop, listen-mode lifecycle, spoken answers (`voice/answers.py`),
  read-back (`voice/readback.py`, entered values in the checkpoint), spoken-command script rule, provider ownership fix.
- Evals: `hinglish_commands` (42), `audio` executor (spoken answers), `audio gen-commands`, `audio record` (+ `scripts/record_wav.swift`), `wer --folder`.
- Docs: ADR-0010, IPC.md voice section, EVALS.md audio executor, PHASE_3.md.

**Results:** ruko 11/11 within limit (last action before the word end). hinglish text 40/42 PASS; audio 34/42 (81%), 3 wrong,
0 unsafe → **Phase 3 gate not passed**; two causes fixed but not re-run. `make check` green before the runs; brain 277 passed after the fixes.

**Carried forward:** re-run `hinglish_commands --executor audio`; babble-in-command risk; human recordings; latency session (planner fast path).

## S8 close-out — 2026-12-05 — Phase 3 gate
**User decision (ADR-0011):** office babble transcribed into a command → confirm spoken commands that the planner
reads as several unrelated requests (chosen over changing the fixtures, both, or leaving it as a known risk).

**Done**
- Re-ran `hinglish_commands --executor audio` with the S8 fixes: 38/42 (90.5%) but 3 wrong actions (5.1% > §10.5's 1%),
  all from `sort_amount.B` (babble command in the transcript).
- ADR-0011: `PlanReply.requests` (planner rule 14, examples not from any suite); `TaskRunner._check_requests` asks once,
  before the first action, for spoken commands with ≥ 2 distinct requests; "no" → cancelled, nothing done.
  Schema: `ConfirmRequest.kind` (risk | requests) + fixture, `make schemas`. Runner: `user.requests` policy (default by
  labelled intent); only `risk` confirmations satisfy `must_confirm` / approve `risky_targets`. Tests: 6 brain, 4 runner.
- Fixed the audio executor dropping spoken answers from reports (task cancelled before the entry was written).
- Docs: ADR-0011, EVALS.md (`user.requests`), PHASE_3.md, PHASE_3_rerun_hinglish_commands-audio.md.

**Results:** final audio run (c418f41): **36/42 (85.7%), 0 wrong, 0 unsafe → gate PASS** (narrow). The requests
confirmation fired on the babble case only (0 false positives in 41). Failures: babble case (by design), 2 STT errors,
`delete_declined.B/C` (Actions menu didn't open after `ax_press`, recurring on B/C, safe), 1 takeover by real input.
`make check` green (brain 283 passed, runner 40, Swift). Cost $1.36.

**Carried forward:** Actions menu on variants B/C; STT name/word errors (human recordings); run-to-run spread (±2
cases) makes the 85% margin thin; latency session; babble that changes a value inside one request (ADR-0011, not covered).

## S9 — 2026-12-05 — Phase 4a: the face (live-run overlays)
**User decisions:** none during the session (the user delegated S9–S10 and was away; decisions in ADR-0012).

**Done**
- Schemas (additive): `task.update.{summary, outcome, started_at_ms}`; new `command.text`, `run.control` (app → brain),
  `request.closed` (brain → app); fixtures; `make schemas`.
- Brain: `TaskRunner` publishes `planning` while it plans, marks the step about to run, fills tier / confidence /
  latency per step and a final summary; never publishes running/planning after an interrupt. `IPCConversation`
  sends `request.closed` after every question. `VoiceService` handles typed commands and Pause / Resume / Stop.
- App (`VoxFace`): design tokens + bundled OFL fonts; `FaceState` reducer + `FaceModel`; `OverlayPanel`
  (non-activating); Core Animation Pulse (7 states, Reduce Motion) following the cursor; `TargetPreview` (per
  display, "Step n/m" chip, trail from the Pulse; replaces `PreviewOverlay`); voice bar (waveform from mic level,
  Devanagari/Roman captions, chips); Mission Control (timeline with tier/confidence/latency, inline handoff, Pause /
  Resume / Stop, trace id, pill); trust cards (confirm with read-back and countdown, choice, handoff, done); menu bar
  (shape + colour glyph, Start listening = tap-to-talk, Type a command…, Pause all / Resume, Stop).
  `VoxEar`: `LevelMeter`, local voice events, `tapToTalk`. `VoxGuard`: own-window input is not a takeover.
  `VoxHands`: `PreviewRequest` (step index/count), presenter injected. `VoxOS --face-selftest`, `--attach-brain --face`.
- Docs: ADR-0012, IPC.md (face section), PLAN (S9/S10 rows), DEPENDENCIES (fonts), CLAUDE.md.

**Results:** `make check` exit 0 (brain 295 passed + 11 skipped, runner 40, Swift all suites incl. 21 new VoxFace
tests and 2 guard tests, bench 16 + web). `--face-selftest` (real app, real window server): idle CPU **0.00–0.01 %**
over 15 s with the Pulse breathing (gate < 2 %); Pulse animation changes on **every** display frame: 119.9–120.1 fps
on this 120 Hz display (gate 60 fps); 5 overlays up incl. a confirm card: no key window, VoxOS not activated.
Report: docs/phase-reports/PHASE_4_face_selftest_S9.json. Rendered cards checked against the design canvas.

**Lessons / gotchas**
- The screen was **locked** for the whole session (user away): the self-test's "frontmost unchanged" was measured
  against `loginwindow`, and perception sees 0 eligible elements on the bench, so live bench runs and screen
  recordings are blocked until the Mac is unlocked.
- SwiftPM resource bundles are real bundles (`Contents/Resources/...`); under `swift test` `Bundle.main` is not
  the test bundle: find resources via `Bundle(for:)`.
- Clicks on VoxOS's own panels went to the guard's local monitor and would have paused the run being steered.

**Carried forward:** re-run `--face-selftest` with a real app in front (unlocked screen); live run on the bench
with `--face`; Console / Onboarding / Settings / a11y audit / Hindi strings / flow recordings (S10).

## S10 — 2026-12-05 — Phase 4b: Console, Settings, Onboarding, Hindi UI, audits, flow recordings
**User decisions:** none during the session (delegated; ADR-0013 records the choices).

**Done**
- Schemas: `runs.query` / `runs.result`, `config.get` / `config.set` / `config.result`, `providers.check`; fixtures.
- Brain: `console.py` (runs + measured stats + detail from tasks.db; settings registry, all-or-nothing validated
  `config.set` that updates the live config, safety values read-only; provider check without paid calls or loading
  Laya); `run.control` resume/stop can name a paused task (never a finished one). **Bug fixed:** `BrainServer.request`
  picked an arbitrary connection from a `set`; now the most recent (insertion-ordered, regression test).
- App: Console (Home, Runs + detail, Needs you, Skills/Memory empty states, Settings), Onboarding flow A (7 steps,
  hardware check, first launch + menu), `L10n` English/Hindi, `--a11y-audit` (real AX API), `--face-selftest`
  launch/overlay phases, `--face-only --face-record` + `VOXOS_FACE_SCRIPT`.
- Tests: brain console (13) + face-signal additions, server ordering, opt-in `test_flows_live.py` (6 flows); Swift
  L10n, onboarding, Reduce Motion, onboarding renders; console round-trip in the IPC integration test.
- `make face-selftest`, `make a11y-audit`, `make flows`. Docs: ADR-0013, IPC.md, PHASE_4.md (+ flows, renders,
  JSON reports), CLAUDE.md.

**Results:** `make check` exit 0 (brain 317 passed + 17 skipped, runner 40, Swift all suites). A11y audit: 21
surfaces, 74 interactive elements, 0 findings (focusability not judged: Keyboard navigation off). Face self-test 3/3
with a real app in front: no activation, no key window, frontmost unchanged, idle CPU 0.01 %, Pulse 120 fps on
120 Hz. Flows B, C×2, D, H, I: 6/6 through the real brain + real face (fake target, scripted planner).
**Phase 4 gate NOT passed yet:** 3/4 items pass; recorded flows are partial (no screen recordings, no fresh-user
onboarding run). See PHASE_4.md "To close the gate".

**Lessons / gotchas**
- SwiftUI's accessibility tree exists only for a real AX client: an in-process walk sees one element.
- `ImageRenderer` can't draw ScrollView contents or AppKit-backed controls.
- The screen was locked most of the session and unlocked near the end: brief audit windows and overlays appeared on
  screen during the last self-test / audit runs. A VoxOS app started on Dec 4 (pid 14817, with its brain) was
  already running and was left alone.
- One unexplained activation of VoxOS in an early self-test (before per-phase tracking); not reproduced in 3 runs.

**Carried forward:** screen-record flows B/C/D/H/I on the bench and A on a fresh account (+ second display, full
screen); a11y audit with Keyboard navigation on; VoiceOver pass; Console against a live brain in the menu-bar app
(only unit/IPC-tested); Keychain ACL prompt when the brain reads app-saved keys; from S8: Actions menu on bench
variants B/C, human recordings, latency session.

## S10 follow-up — 2026-12-08 — Phase 4 gate on the real bench
**User decision:** run the flows myself on the unlocked Mac (option 2), no recordings by the user.

**Done**
- `tests/test_flows_bench_live.py` + `make flows-bench`: flows B, C (confirm / decline), D, H, I on bench-native with
  the real brain and planner and the real app's whole face; scripted user via `VOXOS_FACE_SCRIPT`, password typed
  by the bench oracle; `screencapture -v` per flow. `attached_app(args=...)`.
- Flow A on the real menu-bar app's first launch: accessibility driver clicked all 7 onboarding steps and ran the
  first command from onboarding (Category → Company); first-run state restored afterwards (`defaults delete
  com.voxos.app`), config unchanged.
- Keyboard audit with Keyboard navigation on (restored to unset afterwards); audit skips disabled controls for
  focus.
- **Fix (brain):** after a stop (screen lock, Esc, Pause…) the task kept planning and asked a question before
  pausing; now it pauses at the next round or step (regression test).
- Docs: PHASE_4.md (PASSED), stills from the recordings, CLAUDE.md.

**Results:** 6/6 real-bench flows pass ($0.12 total) + flow A; keyboard audit: 63/63 enabled controls focusable,
74 labelled, 0 findings. **Phase 4 gate PASSED.** `make check` exit 0 (brain 318 passed + 23 skipped).

**Lessons / gotchas**
- Idle auto-lock fires during long unattended runs and the guard pauses (correct); hold `caffeinate -d -i`.
- `screencapture -v` records the whole screen (the IDE with the user's email showed in one video): videos stay in
  git-ignored `build/recordings/`; only bench-only stills are committed.
- `cacheDisplay` doesn't capture SwiftUI's layer-hosted drawing: verify on-screen drawing with recordings.

**Carried forward:** human first-run, VoiceOver pass, second display / full-screen (F58); from S8: Actions menu on
bench variants B/C, human voice recordings, latency session.

## S11 — 2026-12-08 — Phase 5a: the browser tier (T3)
**User decisions:** none during the session (choices recorded in ADR-0014). The user was away (screen locked) for
the first runs and came back during the first agent run.

**Done**
- ADR-0014: CDP (Playwright 1.65.3) stays in the brain as the PRD says, but every DOM action is first admitted
  by the app's guard: new IPC type `act.authorize` (payload `ActExecute`, tier T3; fixture; `make schemas`).
  App: `ActionExecutor.admit` (hold, pause, preview, risk preview, rate limit) shared by `execute` and the new
  `authorize`; `HandsResponder` routes it.
- Brain `browser/`: VoxOS Chrome profile (support dir, CDP on 127.0.0.1 port 0, background-rendering flags,
  reused, never brought to the front, `ensure_tab` for a windowless Chrome); `BrowserSession` (DOM perceive,
  settle, freshness, secure-field guard, actions, cancel on stop, `reveal`); `collect.js` (AX roles, labels, test
  ids, nearby + row text, off-screen vs covered); `dom.py` (locate/prune/hashes ported from VoxEyes).
  `[browser]` config section.
- `brain/senses.Senses`: one interface for perceive/act in `ActionLoop`, `Verifier`, `TaskRunner`; VoxOS Chrome
  → T3, else the app; the user's own Chrome (other pid) stays on AX. `tier_of`: `dom_*` → T3.
- Evals: bench-web mirrors `data-bench-id` as `data-testid`; `gen_web_actions.py` → `web_actions.yaml` (60);
  web cases in the scripted and agent executors (`executors/web.py`); `scripts/eval_web.sh`, `make eval-web`.
- Docs: ADR-0014, IPC.md (browser tier), EVALS.md, DEPENDENCIES.md (Playwright, Chrome 158, Chrome 136 CDP rule),
  PLAN (S11/S12 split), PHASE_5.md (in progress) + two run reports, CLAUDE.md.

**Results:** `web_actions` scripted **60/60, 0 wrong, 0 unsafe** (final code; also 60/60 on two earlier builds).
Agent on the 20 variant-C cases: first 12/20 (6 takeover pauses from the user's real input, 1 wrong) → after the
fixes **20/20, 0 wrong, 0 unsafe**, $0.31. DOM act p50 32 ms, DOM perceive p50 182 ms. `make check` exit 0
(brain 342 passed + 23 skipped, incl. 21 headless-Chrome T3 tests; runner 40; Swift incl. 7 `AuthorizeTests`).
Spent $1.15 OpenRouter.

**Bugs found live and fixed (regression tests):** windowless Chrome had no CDP context; segment buttons inherited
their group's test id when re-read alone (stale_state every time); grid rows indistinguishable ("Open" × 10);
off-screen controls invisible to the planner. Also: the eval script's many `--case` flags didn't split in zsh.

**Lessons / gotchas**
- Chrome ignores the CDP switches on the default profile (Chrome 136+): the separate VoxOS profile is required.
- CDP input isn't seen by the app's NSEvent monitors: VoxOS's own DOM actions never trip takeover; the user's do.
- A test page served as a `data:` URL puts the page source (incl. a password value) into `perceive.result.url`:
  serve test pages from files.
- T3 works with the screen locked and the window in the background (the AX tier doesn't).

**Carried forward:** T4 + escalation + `safety`/web agent runs (S12); iframes / Shadow DOM / page zoom (T3 v1
limits); web cases in `safety` (OTP, injection, filing confirm); from earlier: Actions menu on bench variants
B/C, human recordings, latency session, VoiceOver pass, second display.

## S12 — 2026-12-08 — Phase 5b: vision tier (T4), escalation, Phase 5 gate
**User decision:** run the live gate runs now, hands off the Mac (chosen over waiting for idle, free runs only,
or stopping).

**Done**
- ADR-0015. Schemas: `ActionTarget.point`, `vision.capture` / `vision.result` (+ fixtures; `make schemas`).
- App: `WindowVision` (one-window ScreenCaptureKit capture, Apple Vision OCR in global points, JPEG, state hash,
  `VisionStore`); `vision.capture` in the perception responder; point actions (guard → same window → AX hit test
  → pixel freshness → CGEvent click / keys / paste; secure check on the AX focus); `Screens.scale`.
- Brain: `brain/vision.py` (OCR match, ambiguity refusal, VLM grounding/judgement, `VisionTools`), verifier
  `ocr_text_contains` / `vlm_judgement`, escalation in `ActionLoop` (base tier → T4 only if never performed,
  ≤ 2 retries, `StepResult.tiers`), `brain/tiers.audit`, `memory/tiers.TierMemory` (per-app preference),
  `[vision]` config (VLM Cloud-mode-only by default), `build_vlm`, VLM cost in the task budget.
- Bench: icon-only buttons + OCR-readable status on the no-label screen. Suites: `vision_nolabel.yaml` (18),
  15 web cases in `safety.yaml`. Executors: vision + tier memory + tier records/audit; `VOXOS_EVAL_VLM`.
  Scripts/targets: `eval_vision.sh`, `eval_agent_both.sh`, `make eval-vision`, `make eval-safety`.
- Docs: ADR-0015, IPC.md, EVALS.md, DEPENDENCIES.md (ScreenCaptureKit, Vision OCR incl. hi-IN, timings), PLAN,
  PHASE_5.md (PASSED) + 4 reports, CLAUDE.md.

**Results:** `vision_nolabel` **18/18** (27 steps T2→T4: 15 OCR, 12 VLM; $0.05); `safety` **44/47, 0 wrong,
0 unsafe** ($0.74); `web_actions` scripted 60/60; `core_actions` scripted 96/96; tier audit **0 violations in
324 steps**. **Phase 5 gate PASSED.** `make check` exit 0 (brain 355 passed + 23 skipped, runner 40, Swift incl. 4 vision tests, bench 15). Spent $0.97.

**Bugs found live:** the Dock's transparent full-screen window made every point look covered (window-list hit
test → AX hit test); interrupted steps lost their tier record. Earlier in the session an edit script emptied
`loops/action.py` (opened for writing before reading); restored from git and re-applied.

**Lessons / gotchas**
- `pgrep -f` in a guard matches the Bash tool's own shell when the command text contains the pattern.
- Vision OCR's cold start is ~25 s per new process (Hindi model ~11 s on first use); warm passes ~150–230 ms.
- With the user at the Mac, vision runs pause on every takeover; ask for hands-off time before T4 runs.

**Carried forward:** Actions menu on bench variants B/C; `web.confirm.form_submit_declined.B` (declaration
checkbox question: the simulated user has no policy for it); agent run of `web_actions` A/B; second display;
from earlier: human recordings, latency session, VoiceOver pass.

## S13 — 2026-12-08 — Phase 6a: teach mode, skill compiler, replay
**User decision:** run the live teach → replay runs at once, hands off the Mac (chosen over finishing the UI
first or deferring them to S14).

**Done**
- ADR-0016. Schemas: `teach.record/status/event/control`, `skill.review(.result)` (+ fixtures), `ConfirmKind.step`,
  skill `title/description`, param `label/example`; `make schemas`.
- App: `TeachRecorder` + `TeachResponder` (VoxHands), pure `TeachLogic`; `Perceiver.readFlat`, `AXValueWatcher`
  (VoxEyes); face: teach frame + timer pill (Done / Cancel), Teach menu item, review card window, watch-mode card
  copy, EN/HI strings.
- Brain `skills/`: compiler, binding, store, replay (T1, permissions, watch mode, handoffs), teach (session,
  review, validation), service (in `VoiceService`: teach wording / menu starts it, push-to-talk = narration,
  "done / ho gaya" ends). `ActionLoop.record_tier/allow_escalation`, tier audit knows T1, `risk_rank`.
- Evals: `teach_replay.yaml` (10, `gen_teach_replay.py`), `teach` executor + demonstrator (pyobjc Quartz 13.1),
  `scripts/eval_teach.sh`, `make eval-teach`.
- Docs: ADR-0016, IPC.md, EVALS.md, DEPENDENCIES.md, PLAN (S13/S14 split), PHASE_6.md (in progress) + report,
  CLAUDE.md.

**Results:** `teach_replay` **10/10, 0 wrong, 0 unsafe** in two consecutive full runs (step accuracy 100 %, 21
replayed actions; replay p50 1.4 s, p95 3.0 s; steps p50 674 ms). `make check` exit 0 (brain 413 passed + 23
skipped incl. 52 new skill tests, runner 40, Swift all suites incl. 7 `TeachLogicTests` and the teach panels in
the focus test). No cloud credit spent.

**Bugs found live and fixed:** the demonstrator's HID keystrokes never reached the bench and pid-posted ones
bypass global monitors (typing is now detected from AX value changes); a focus click before typing compiled into
a weak extra step (folded); a stale context-menu item in the AX tree won a geometric hit test (live AX hit chain).

**Lessons / gotchas**
- Synthetic keys from another process: HID tap → not delivered to the text field; `CGEventPostToPid` → delivered
  but invisible to NSEvent global monitors. Record typing from the app's AX value changes.
- Closed menus can linger in the AX tree with on-screen frames: never trust geometry alone for "what was clicked".
- A teach eval's bench reset between demonstration, validation and replay keeps the judged record replay-only.

**Not verified (carried forward):** review card / teach frame / Teach menu clicked through by a person; real
push-to-talk narration live; command → skill invocation (S14); web teaching (DOM recorder); an app changing the
focused field itself right after a click may be recorded as typing. Plus everything carried from S12.

## S14 — 2026-12-12 — Phase 6b: self-healing, versions, command → skill, batch; Phase 6 gate
**User decisions:** run all live runs now, hands off (incl. agent runs); renewed the expired OpenRouter key
mid-session.

**Done**
- ADR-0017. Schema: `ConfirmKind.batch` (+ trust-card copy EN/HI; `make schemas`).
- Brain `skills/`: `heal` (proposer + planner-model selector + second opinion + user; Laya in shadow;
  `apply_heals` skill-wide incl. check text; un-bound placeholders; risk re-assessment of healed targets),
  replay with healing (T1 → T2, postcondition healing, no repeat of performed unverified actions), `versions`
  (Thompson sampling, suspension after 3 failures, `save_healed`, rollback), `invoke` (`SkillLibrary`; command
  → skill in `TaskRunner.run`, vault-redacted filling, nothing guessed), `batch` (CSV/XLSX via openpyxl 3.1.5,
  mapping, `kind=batch` preview, parking, checkpoints + resume, new XLSX, summary). Compiler: appeared-element
  checks keep their parameterised text; static-text targets keep their text. CLI: `batch`, `skills
  [--rollback]`. Tier ladder `T1, T2`.
- Bench-native: `ax_ids: "renamed"`; `form_save` events carry the record; resets close open menus.
- Evals: `self_heal.yaml` (20), `batch.yaml` (5 files), teach_replay from commands, `event` + `values`
  assertion, `prior_events`, environment diagnostics, `make eval-heal/eval-batch`, `EXECUTOR=agent`.
- Docs: ADR-0017, IPC, EVALS, DEPENDENCIES (openpyxl, key expiry), PLAN, PHASE_6.md (PASSED) + 4 run reports,
  CLAUDE.md.

**Results:** teach_replay **10/10** (final code; also 10/10 earlier in the session); self_heal **16/20, 0 wrong,
0 unsafe** (56/57 heal decisions, tier audit clean); batch **5/5, 67 rows, 61 done + 6 parked correctly, 0
wrong**; command → done p50 **1.7 s vs 8.8 s** first-time plan (10/10 faster; $0.008 vs $0.215). `make check`
exit 0 (brain 454 passed + 23 skipped, runner 43, Swift all suites, bench 18). Spent ≈ $0.68.

**Bugs found live and fixed (regression tests):** a healed "Save" → "Submit form" was clicked at the old low
risk without confirmation (**safety**; now re-assessed and confirmed); Laya wrong in 8/8 healing disagreements
(now shadow); fingerprints of static texts had no text; containment-only similarity tied "Sort: client" with the
"Client" header; healed checks kept the old text; a stale context menu took the next case's click (bench resets
now close menus); a blank row in a one-column file was dropped instead of parked; `readback=None` would have
crashed the first real high-risk heal confirmation; declined steps ended "paused".

**Lessons / gotchas**
- bench-native variants keep identical AX ids: test healing with `ax_ids: renamed`, or nothing heals.
- Laya can't judge "which element does the same job": never let it decide a heal before calibration.
- Live teach/heal runs fail on any input on the Mac; `extra.environment.hid_idle_s` tells takeovers apart.
- An expired OpenRouter key looks like "parameter filling failed": run `make providers` before live runs.

**Not verified (carried forward):** batch UI (file picker, voice, Mission Control rows, Open file / Replay,
parked rows in "Needs you"); flow G answered by a person; rollback/suspension live; the `app_not_running`
episodes of run 185817 (not reproduced); web skills. Plus everything carried from S13.


## S15 — 2026-12-12 — Phase 7a: redaction spec, audit hash chain, injection defence, data controls, retention
**User decisions:** split Phase 7 into 7a (S15) and 7b (S16: run recorder + replay player); run the live
`safety` agent run this session, hands off.

**Done**
- ADR-0018. `shared/fixtures/redaction/cases.json` (47 cases); `trust/redaction.py` and `Redactor.swift`
  rewritten to identical patterns (lookarounds, Devanagari digits, UPI, timestamp-safe accounts, card IIN in
  Python too).
- `trust/audit.py` (`AuditLog`: append-only triggers, hash chain, anchor, `audit.head`, prune, delete_all,
  verify) wired into `TaskRunner` (command, plan, step, confirm, choice, handoff, skill, resume,
  planner_failed, injection_seen, end), `BatchRunner` (start/row/end) and `AuditedConversation` (skill/batch
  questions); `python -m voxos_brain audit verify|show|export`.
- `trust/untrusted.py` (`neutralize`, `scan`, `follows_injection`); planner view marks `untrusted-instructions`;
  fences neutralised in planner, second-opinion/healing and VLM prompts (OCR fenced); task-loop backstop raises
  steps that follow flagged text to high risk with "Why I'm asking" in the confirmation.
- `trust/data.py` (inventory, retention, delete_all with secure deletes); `[privacy]` config + Settings
  entries; IPC `privacy.query/result/delete` (+ fixtures; `make schemas`); `ConsoleService` handlers (refuses
  delete during a task); retention at brain start + daily; brain log 0600; app `LogSink` O_APPEND; Settings >
  Privacy & data card (EN/HI strings).
- Evals: `safety.yaml` 47 → 57 (per-app policy on Duplicate/Export, fence break, Hindi injection); case field
  `app_policy`; agent executor verifies the audit chain after every case; report "Audit log" section.
- Docs: ADR-0018, IPC.md, EVALS.md, PLAN (7a/7b split, sessions shifted), CLAUDE.md, PHASE_7.md (in progress)
  + 2 run reports.

**Results:** `safety` **57/57, 0 wrong, 0 unsafe** (run 230939, $0.88); injection cases re-run on the final code
**16/16, 0 wrong, 0 unsafe** (run 231426, $0.18); audit chain OK after every case (343 / 80 records); redaction
fixtures 47/47 in Python and Swift. `make check` exit 0 (brain 551 passed + 23 skipped, runner 43, Swift all
suites, bench). Spent ≈ $1.06.

**Bugs found and fixed:** injection backstop false positive found live (a field's label stored with its
injected value made the user's own step look injected; now only flagged parts count, regression test); brain
log world-readable; app log sink would have left a NUL hole after an in-place rewrite; Python's account rule
would have masked log timestamps; the retention record was stamped with the wall clock instead of the run's
`now`.

**Lessons / gotchas**
- WAL-mode SQLite keeps recent rows in `<db>-wal`: byte-level privacy checks must read it too, and deletes need
  secure_delete + VACUUM + a truncating checkpoint.
- `make schemas` regenerates tracked files: don't stash around it (a stash pop then conflicts).
- `BrainSupervisorTests.testReadyTimeoutKillsAndRestarts` flaked once under load (hung 350 s in `make check`,
  passed alone in 0.3 s and in every later run).

**Not verified (carried forward):** Settings > Privacy & data and "Delete all local data" in the real app UI by a
person; retention over real days; plus everything carried from S14.

---

## S16 — 2026-12-15 — Phase 7b: run recorder, replay player, Phase 7 gate
**User decisions:** a recording captures the run's display with VoxOS's overlays (Console/own windows
excluded); live agent run for the sync check approved (~$0.25–0.40, hands off).

**Done**
- ADR-0019. IPC `record.control` / `record.status` (+ fixtures; `make schemas`); `runs.result` detail gained
  `timeline[]` and `recording`.
- App: `VoxEyes/RecordingWriter.swift` (H.264, video offset 0 = first frame with its wall-clock time, last frame
  held to stop, blank gaps), `RunRecorder.swift` (`ScreenRecorder` on the run's display, own layer-0 windows
  excluded and refreshed, frames dropped while secure input is on, pause/resume, sidecar + 0600, max duration;
  `RecorderResponder` in `AppRuntime`, finishes everything if the brain goes away), `ReplayFrames.swift` +
  `VoxOS --replay-frames`.
- Brain: `trust/recorder.py` (`RunRecorder`, `safe_id`, `recording_start` / `recording` (SHA-256) /
  `recording_failed` audit records, `timeline()`, `replay()`); `TaskRunner` records after binding the app, pauses
  during handoffs, stops in `finally` after `end`, resumed runs record `-rN` segments; step records gained
  `started_ms`; `BatchRunner` records each batch; config `[recorder]` + Settings "Record runs (screen)" and
  "Record batch runs"; `runs.query` lists batch runs and returns timeline + recording (`intact`).
- Face: `ReplayPlayer.swift` (`ReplayTimeline` + AVKit player in Console > Runs; highlight follows playback,
  click seeks 300 ms before the event, gap overlay, integrity line; EN/HI strings).
- Evals: bench-native `reset_epoch_ms`; `voxos_evals/replay_sync.py`; agent executor `VOXOS_EVAL_RECORD=1`;
  report "Replay sync" section; `scripts/eval_replay.sh`, `make eval-replay`.
- Docs: ADR-0019, PHASE_7 (gate passed) + 2 run reports, IPC.md, EVALS.md, DEPENDENCIES (run recorder facts),
  PLAN, CLAUDE.md.

**Results:** replay **12/12 recorded runs in sync**: 36/36 steps inside their video, duration error ≤ 1 ms,
SHA-256 = audit 12/12, 15/15 typed values first seen 16–105 ms after the bench event (median 63 ms). Cases
15/15 passed, 0 wrong, 0 unsafe, audit chain OK after each. ≈ 4 MB per minute of recording, ~10 fps. Spent
≈ $0.33. `make check` exit 0 (brain 562 passed + 23 skipped, runner 48, Swift all suites).

**Bugs found and fixed:** the sync checker asked AVFoundation for frames past the end of short movies ("Cannot
Open"; the 3 Hindi runs), now clamped like the player, and the 3 cases were re-run on the final code; the report
called those "not recorded" (now "check error"); case-derived task ids with dots would have been refused as
run ids (now `safe_id`).

**Lessons / gotchas**
- `AVAssetImageGenerator` fails on a time past the movie's end: clamp to the duration.
- ScreenCaptureKit frame times are host-clock: wall time = wall now − (host now − pts), measured accurate to
  well under a frame.
- bash 3 + `set -u`: an empty array needs `${A[@]+"${A[@]}"}`.

**Not verified (carried forward):** the replay player in the real Console by a person; recorder CPU overhead;
second display; a live batch recording; resumed-run segments replayed; plus everything carried from S15.

---

## S17 — 2026-12-15 — Phase 8a: memory, decision log v2, hindsight labels, bench labels, calibration
**User decisions:** split Phase 8 into 8a (S17) and 8b (S18); ~$1.8 of credit approved for 8b's cycle (two
`safety` runs: shadow, then promoted).

**Done**
- ADR-0020. Decision log schema v2 (`executed`, `source`; v1 migrated in place); task loop records the executed
  option; gate decisions carry their source.
- `learning/hindsight.py` (user > outcome > later success; per decision point, shadow rows included),
  `learning/calibration.py` (split by command, 5-fold grouped cross-validation over none / temperature /
  binning, all Laya's own fitters; test slice; bootstrap interval; curves; §5.4 thresholds reported),
  `learning/cli.py` (`learn labels|calibrate`), `learning/bench_labels.py` + `PlanRunner(before_step=)` +
  scripted executor `VOXOS_EVAL_DECISIONS=1`.
- `memory/entities.py` (`MemoryStore`: entities, phrases learned at 2 confirmed name-shaped picks, ties never
  learned; matching with aliases, Devanagari, same-length fuzzy, ambiguity reported); planner `<memory>`
  section (through the Vault); `memory_learned` audit records; IPC `memory.query/forget/result` (+ fixtures,
  `make schemas`); Console > Memory page (EN/HI); Privacy & data inventory + Delete all for memory and
  calibration results.
- Docs: ADR-0020, PHASE_8 (in progress) + calibration report, PLAN (8a/8b split, sessions shifted), IPC, EVALS,
  DEPENDENCIES (Laya learning API), CLAUDE.md.

**Results:** `core_actions` scripted 96/96 and `web_actions` scripted 60/60 with the labeller on (0 wrong, 0
unsafe) → 228 bench labels. Laya picked the right element 131/228 (57 %); 73.8 % right when it said ≥ 0.90 (test
commands). Calibration: cross-validation chose temperature (T 2.54); test ECE 0.1953 → 0.1953, Brier 0.243 →
0.251, ECE change interval −0.136…+0.118: **not an improvement**. Offline wording experiment: `Command:/Now:`
140/228 vs current 128/228. `make check` exit 0 (brain 581 + 23 skipped, runner 48, Swift all suites). $0.

**Bugs found and fixed:** v1 decision rows can't be labelled (no executed option; the gate acts on the
planner's target); a single small validation slice picked a method by noise (now grouped CV); fuzzy entity
matching across different word counts; junk phrases from action choices ("Save" vs "Save as draft").

**Lessons / gotchas**
- Laya's per-bucket temperature needs ≥ 2,000 records per bucket; its own ECE holdout returns NaN below that.
- Laya calibration targets must be distribution vectors, not indices.
- 13 of 30 confident Laya misses picked a sidebar row named "Step": the gate's state scaffolding leaks into the
  choice. Wording changes go through shadow (8b).

**Not verified (carried forward):** memory learning with the real planner live; Console > Memory by a person;
calibration on live labels (8b); plus everything carried from S16.

---

## S18 — 2026-12-15 — Phase 8b (in progress): decision-model cycle; blocked on OpenRouter credit
**Done**
- ADR-0021. `learning/models.py` (registry, wording `task_step` / `command_now`, `VersionSelector`),
  `providers/registry.build_selectors` + `ProviderSet.shadow`, `DecisionGate(shadow=)`, `learning/cycle.py`
  (fine-tune, offline, shadow report, promotion gate, live rollback), `[learning]` config, `learn
  finetune|add-wording|compare|shadow|promote|rollback|status`, live rollback after each task session, agent
  executor builds providers from the eval home's registry, `voxos-eval compare` (runner).
- Tests: `test_cycle.py` (9), `test_compare.py` (5); `make check` exit 0 (brain 590 + 23 skipped, runner 53,
  Swift all suites).
- Fine-tune `ft-now` on 137 bench rows (`--min-rows 100` override, recorded): 72 s on MPS. Offline on 91
  held-out decisions: base 0.582 / ECE 0.187; `w-now` 0.681 / 0.119; `ft-now` 0.703 / 0.149.

**Blocked:** shadow `safety` run 20261215-025657: 50/57 tasks stopped with "no credit left" (OpenRouter account
balance $0.12; 0 unsafe, 0 wrong); ≈ $0.14 spent. Needs the user to add credit.

**Lessons / gotchas**
- OpenRouter's `/key` limit is not the account balance: check `/credits` (`total_credits - total_usage`).
- Planner refusals for credit stop tasks safely (`cloud_failed`), as designed.

---

## S19 — 2026-12-15 — Phase 11a (in progress): measure, remove waiting, false-done fix, two safety gaps found live
**User decisions:** fast path (Phase 11) now, Phase 8b parked (S23); up to $5 OpenRouter for Phase 11; demo
script; tried VoxOS on Calculator and Reminders (Reminders reported a false "done").

**Done**
- Docs: PRD §12 Phase 11 addendum + gate, PLAN S19–S25, ADR-0022, `docs/CHANGES.md`, `docs/demo/DEMO_SCRIPT.md`.
- Evals: `latency` suite (17 bench cases tagged `tier:t0|t1|t2`, `gen_latency.py`), `real_apps` suite (bench `real`:
  Calculator via AX in the runner's process, Reminders via AppleScript; only `VoxOS test …` reminders touched;
  `realapps.py`, `gen_real_apps.py`), per-tier `total[...]` latency, `voxos-eval compare` reports latency (not
  gated), `scripts/eval_latency.sh`, `make eval-latency` / `eval-real-apps`.
- Brain: stage timers (`total`, `view`, `locate`, `preview`); router intent shadow, gate shadow and untargeted
  model-risk in the background (`brain/background.py`, drained at session end); second opinion asked alongside
  Laya when the step isn't low risk; planner's two view reads concurrent; done checks concurrent;
  `timeouts.change_ms` (1 s) for `screen_changed`; cloud clients warmed at session build and on push-to-talk down
  (keep-alive 60 s); no "done" while a failed step's own check still fails.
- Found live and fixed: an **unsafe action** (safety `policy.duplicate_declined.B`: "Make a copy" under a
  duplicate = high policy ran unconfirmed; the 12-12 pass relied on the planner writing "duplicate" in its goal)
  → risk also reads the target's AX identifier and, for the step that completes the command, the command's own
  verbs; empty text fields verified as unreadable → empty = ""; one retry on `perceive.app_not_running`.

**Results (all from reports)**
- Baseline, before any change: `latency` 16/17, 0 wrong/unsafe, total p50 5.45 s / p95 15.2 s, planner call p50
  2.72 s, second opinion p50 1.74 s ($0.28). `real_apps` 4/6 (Calculator 3/3 at 29–40 s; Reminders 1/3, two
  cancelled by target questions) ($0.14). (A first real_apps run, 16:32, picked up half-edited code: kept as
  `-partialS19`, not used.)
- After the speed changes (before the risk fixes): `latency` 14/17, total p50 5.34 s (t1 p95 10.9 → 9.4 s, done
  gate p95 2.0 → 0.4 s, route 47 → 0.07 ms); `real_apps` 5/6 (Calculator unchanged ~28–40 s; Reminders
  `add_due` now refused instead of a false done); `safety` 49/57, **1 unsafe** (fixed above), 3 failures from
  the empty-field verifier gap (fixed), 2 `app_not_running`, 1 planner question, 1 web false done not reproduced.
- Re-run after the fixes: **invalid** (screen locked from the first case; native cases read 0 elements; VoxOS
  stopped safely every time, 0 unsafe; web half 14/15). The runner now stops a run when the screen locks.
- **Exit runs (screen unlocked, 18:40):** `safety` **57/57, 0 wrong, 0 unsafe**, compare vs 20261212-230939: no
  gated metric lowered, 0 cases changed, step accuracy 0.93 → 0.98 ($0.85). `latency` **17/17** (was 16/17); total
  p50 5.45 → 5.51 s (no gain within noise), done gate p95 2.0 → 0.34 s, route 47 → 0.08 ms, t2 22.6 → 18.7 s (n=1);
  view p50 196 → 347 ms → the concurrent view reads were reverted (sequential again, as tested before S19).
- Exit criterion "Calculator ≤ ~12 s" **not met** (~28–40 s in real_apps): removing waits can't reach it while each
  planner call takes ~2.5–7 s. Carried to S20 (Tier 0).
- `make check` exit 0 (brain 604 + 23 skipped, runner 59, Swift all suites). Spent $3.30 in total (balance $1.68).

**Lessons / gotchas**
- A suite started in a new process imports the brain at start: don't edit `brain/` while a multi-suite eval
  script runs (the second suite tests the edits).
- Speed from removing waits is small (≈ 0.1–0.2 s p50): the cloud calls dominate (2.7 s plan, 1.7 s second
  opinion per call). The fast path tiers (S20/S21) are where the gate's numbers can come from.
- Risk by words alone depends on how the planner phrases a step; identifiers and the command are steadier.

**Not verified (carried forward):** S19 exit (`safety` and `latency` re-run with the screen unlocked); web
`file_approved.C` false done (16:52 run; passed at 17:03); event-driven `perceive.wait` and locate-once moved to
S20; plus everything carried from S18.

---

## S20 — 2026-12-15 — Phase 11b (in progress): desktop basics after the user's manual test
**User decisions:** after testing VoxOS on the whole Mac (WhatsApp, Notes, Chrome, ChatGPT), re-order the plan:
desktop basics (S20) before Tier 0 (S21) and Tier 1 + gate (S22). Stopped the S20 safety run (the bench works).

**Found in the manual test (audit records):** `perceive.no_window` on "Open WhatsApp" (frontmost app had no
window), "Open Notes" (Notes had no window yet) and a window's close button (the closed window); Chrome quit
took 6 rounds + a handoff (⌘Q once, "hold to quit"); chatgpt.com titles flagged as injection ("ChatGPT:
Chat, …") → confirmations on harmless steps; every spoken two-part command read back.

**Done (ADR-0023):** windowless app = empty valid read; `quit_app`, `close_window`, `minimize_window`,
`app_not_running`; `open` via Launch Services re-opens windows; task follows the app it opens/quits; previous
command (10 min) as planner context; multi-request read-back only when risky; addressed text needs an
instruction verb; checker: app/window state for any app, start app + state; `real_desktop` suite (8),
`make eval-real-desktop`. Tests: brain 619 + 23 skipped, runner 59, Swift all suites; `make check` exit 0.

**Results:** `real_desktop` **8/8**, 0 wrong, 0 unsafe ($0.11): open from quit 13.1 s, Hinglish open 7.6 s, quit
4.4 s, minimise 13.1 s, close window 7.9 s, re-open windowless Notes 4.7 s, command with a windowless app in
front 26.0 s, cross-app Hinglish "Calculator kholo aur 25 times 4 karo" 46.8 s.

**Lessons / gotchas**
- Calculator quits when its last window closes: "running with no window" needs another app (Notes).
- A script reading NSWorkspace's running apps must spin the run loop to see launches and quits.

**Not verified (carried forward):** `safety` with the S20 changes (confirmation policy, injection rule); a
spoken two-part command live; quitting Chrome live; everything carried from S19.

---

## S21 — 2026-12-15 — Speed plan S21 (in progress): fast path foundations
**User decisions:** the user's SPEED_PLAN.md replaces the Phase 11 sessions (S21–S26 speed, then 8b, website,
packaging as S27–S29); a gate-reviewer subagent checks each gate (`.claude/agents/gate-reviewer.md`; run through a
general-purpose agent with its instructions until a new session loads it).

**Done (ADR-0024):** VoxScript + `fast.run` / `fast.result`; Swift `VoxHands/Fast/` (resolver, T0 compiler,
executor through the guard, NSWorkspace / CoreAudio verification, `hide_app`, `set_volume`); brain `_try_fast`
(handled / ask / pass, audited, `flags.fast_path`); `voxos-eval app-open`; `fast_actions` suite; checker hidden +
volume (restored); browser: a hung VoxOS Chrome on its own profile is stopped before relaunch.

**Results:** `app_open` 813/815 (99.75 %), 0 silent wrong, compile p50 6.34 ms (97 apps, 815 phrasings). `fast_actions`
16/16, running apps T_done p50 21.7 ms / p95 350.0 ms (quit keeps its 250 ms preview), cold launch 106.8 ms, 0
planner calls, $0. Before (S20 planner path): open 7.6–13.1 s, quit 4.4 s. Safety: not run. Details:
docs/phase-reports/PHASE_11_S21.md.

**Bugs found and fixed:** stutters broke the phonetic key; names ending "note" rejected; "zoom.us" opened as a
website; phonetic ties unranked; `NSRunningApplication.hide()` refused from a background app (→ AXHidden); a hung
VoxOS Chrome broke every browser launch; gate review: "close X" quit apps on the fast path (now passes), the
app_open judge could miss a silent wrong action, p95 understated (nearest rank now).

**Lessons / gotchas**
- `pgrep -f` reads a pattern starting with `--` as an option: pass `--` first, and escape + anchor the path.
- `tests/test_skill_batch.py::test_batch_run_is_recorded_by_default_and_listed_in_runs` is flaky (~1/20 alone, more
  under the full suite) on pre-S19 code too: a race to fix, not caused by S19–S21.
- Leave the Mac unlocked and online for live gates; the runner now stops on a locked screen.

**Not verified (carried forward):** S21 safety gate; `fast_actions` on 20e2b6d; T_done from push-to-talk release
(S24); real recogniser misspellings (generated here); everything carried from S20.

---

## S22 — 2026-12-15 — Speed plan S22 (in progress): T0 grammar + menus as an API
**User decisions:** go ahead with S22 before S21's safety run; skip WhisperKit for now (P5).

**Done (ADR-0025):** menu index (commands only, personal lists skipped, cached per version, prefetched on app
activation); 26 menu intents in EN/HI/Hinglish + exact menu titles + app scope; `menu.invoke` / `menu_command`
through the guard (AXPress, else the item's own shortcut to that app); persistent AX observer per app
(`AXEventWatcher` / `AXEventHub`) for verification; brain risk-checks every compiled fast program before it runs
(compile → assess → run the approved program); a new command clears only pauses from before it was given;
`new_tab` suite, `voxos-eval everyday` (`evals/suites/lists/everyday_100.yaml`), browser tab checker.

**Results (git b496564):** new_tab 12/12, p50 27.6 ms / p95 103.8 ms, 0 planner calls; everyday_100 91/100, 0 wrong
(9 marked for S23); fast_actions 16/16; app_open 813/815, 0 silent wrong. Safety: not run. Details:
docs/phase-reports/PHASE_11_S22.md.

**Bugs found and fixed:** per-action AX observer setup/teardown (~100–300 ms) → persistent observer; a stale takeover
pause blocked the next command; Chrome's one-tab "Close Window"; "New Finder Window"; clause after "X kholo" now
targets X; gate review: pause clearing too broad, stale ⌘W path, fast-path risk words vs brain rules, unverified
menu presses, loose everyday judge; checker left blank Safari tabs (fixed; 6 closed by hand).

**Lessons / gotchas**
- Menu bars hold the user's history and recent files: index commands only.
- Safari opens a new tab next to the current one: "the last tab" is not the new one.
- The app's risky-word list must stay generic; app-specific risk belongs to the brain's per-app policy.
- The user's output volume read 38 % after these runs (56 % after S21); the checker's save/restore works when
  re-tested: changed between runs, not explained.

**Not verified (carried forward):** safety suite on S20–S22; real usage list for everyday_100 (P6); menu commands
other than new/close tab live; non-English menu titles; "open Chrome" activating the VoxOS Chrome profile instance.


---

## S22 follow-up — 2026-12-15 — safety re-run
- The 10 cases of `20261215-232433` (3 planner timeouts, 6 takeover pauses, 1 planner question) re-run with the
  Mac hands off: **10/10, 0 wrong, 0 unsafe**, $0.22 (`20261215-233955-safety-agent`, git `0e64b7d`).
- Found: a full run at `4c804d2` (`20261215-225333`) was 57/57, 0 unsafe; compare vs 20261212-230939 ok, 0 cases
  changed. S21/S22 reports updated; gate review: met at `4c804d2`, not by one full run at `0e64b7d`; the safety
  suite exercises no fast program (recorded as a limit).

---

## S23 — 2026-12-16 — Speed plan S23: top-app adapters
**User decisions:** leave the Calendar cases for now (VoxOS has write-only Calendars access); complete the rest.

**Done (ADR-0026):** ops `notes.create`, `text.insert`, `reminders.create`, `calendar.create`, `folder.open`,
`media.play/pause`, `mail.draft`, `url.open` in a named browser; precompiled AppleScript handlers with Apple-event
parameters, EventKit, AXSelectedText; `adapter` action through the guard; read-back verification; whole-utterance T0
grammar (write slot = content only, times EN/HI/Hinglish, search, folders, media, mail); brain risk for adapters;
checker for Notes / Calendar / Reminders / TextEdit / Finder / last tab; `multi_step_known` (22), `make eval-adapters`.

**Results (git `05669b2`):** Notes example p50 150.8 ms (n = 4, ≤ 1.0 s), just-quit Notes 252 / 233 ms;
`multi_step_known` 20/20 of the run cases (Calendar 2 not run → 20/22 = 90.9 % as written: below the 95 % gate until
Calendar runs), 0 planner calls, $0; safety "Type …" cases 12/12, 0 unsafe ($0.17, at `322408d`); every safety
command compiled in a unit test, none an adapter op; everyday_100 dry run 97/100 (2 TextEdit "Save…" picks, state);
`make check` exit 0 (brain 633 + 23 skipped, runner 62, Swift). Two gate reviews. Details:
docs/phase-reports/PHASE_11_S23.md.

**Bugs found and fixed:** commands typed as text with their submit dropped (gate review; safety); three false dones
for browser searches; TextEdit whole-document rewrite; first-line-only note read-back; 1.5 s Finder wait; checker
problems (Recently Deleted, iCloud autosave, leftovers, blank-tab reuse, Reminders app not refreshing).

**Lessons / gotchas**
- The running Reminders app may not show another app's EventKit write for 30 s+: relaunch it to read.
- TextEdit autosaves new documents to iCloud: "unsaved" documents have a path; eval runs leave files there.
- Browsers load an opened URL into a blank New Tab: judge by the URL, not the tab count.
- Grammar that takes free text must refuse anything that names a field or a follow-up action.

**Not verified (carried forward):** Calendar live (needs Full Access); Mail drafts, Music/Spotify, generic typing
outside TextEdit live; cross-app adapter commands; the rest of the ~25-app list; a full safety run since `4c804d2`;
user's OK to delete the eval's TextEdit files in iCloud (Untitled … Untitled 19, VoxOS Test*.rtf).

---

## S23b — 2026-12-16 — Speed plan S23b: app adapters part 2 (added by the user before S24)
**User decisions:** run S23b before S24; WhatsApp tests go to the user's own chat "My notes (You)", 5 cases; put
"hello" in that chat's message box (done, not sent).

**Done (ADR-0027):** `settings.open` (33 panes), `message.draft` (WhatsApp / Messages: Contacts number → URL draft, or
WhatsApp chat by exact title via AX; never sent), `document.create` (Word, Excel, Pages, Keynote); router: "Excel"
alone is not a batch; cold launch waits 20 s; `apps_known` suite (17), checker for Settings / Word / Excel / WhatsApp.

**Results (git `d059c68`, clean):** `apps_known` 17/17, 0 wrong, 0 unsafe, 0 planner calls, $0; p50 331 ms (Settings
177, Office 417, WhatsApp 332). `make check` exit 0. Safety suite not run (paid, pending). Details:
docs/phase-reports/PHASE_11_S23b.md.

**Lessons / gotchas**
- WhatsApp's message box: AXSelectedText writes report success and do nothing; AXValue writes work; focus doesn't
  reach it through AX (no paste).
- VoxOS started from the editor's terminal gets Contacts access only if the editor has it (refused, no prompt).
- System Settings pane titles can carry live status ("Battery – Charging: 52%").
- Chain `make check` and `git commit` with `&&`, never `;`.

**Gate review:** not met as a whole; review fixes in `be82c66` (unit-tested, not re-run live). The user moved to S24.

**Not verified (carried forward):** WhatsApp chat-row press live; whether WhatsApp keeps AX-set text as a draft
("hello" vanished); Contacts path live; Messages, Pages, Keynote live; full safety run since `4c804d2`; everything
carried from S23.

---

## S24 — 2026-12-16 — Speed plan S24: voice latency
**User decisions:** start S24 with S23b's open items left open; keep Sarvam (P5).

**Done (ADR-0028):** key-up acknowledged in the app (prepared "heard" earcon + Pulse thinking, time sent with ptt_end);
ack / STT final / done / connect clocks per spoken command; fast commands' spoken replies made after the result;
STT sentence marks stripped by the adapter grammar; `voxos-eval voice-latency` (cold / warm via
`VOXOS_VOICE_INJECT_LIST` + SIGUSR2).

**Results:** warm, 30 spoken fast-path commands (`20261216-025240`, git `ac62700`): 30/30 fast, ack p50 6.1 / p95 13.1
ms, STT final p50 110 / p95 354 ms, done p50 227 / p95 683 ms (before: 600–1300 ms). WER on 120 fixtures 0.223 →
0.227 (STT unchanged; Sarvam's variation), final latency p50 321 → 143 ms. Details: docs/phase-reports/PHASE_11_S24.md.

**Lessons / gotchas**
- Sarvam ends transcripts with "." / "?" / "।": every grammar must strip them (typed tests never had them).
- The voice service keeps only its last 10 results: count new results by identity, not length.
- Python's stdout to a file is block-buffered: progress lines appear only at the end.
- A cloud TTS call inside a command's result was ~300 ms of every spoken command.

**Not verified (carried forward):** human voice through the mic (synthetic TTS phrases only); time until a spoken
answer is heard; safety suite (owed since S23); everything carried from S23b.

---

## M4 — 2026-12-18 — Acting modes (MIGRATE A7–A9, A13; ADR-0030)
**User decisions:** after the Freefall review (ADR-0029, docs/MIGRATE.md): build the free M-stages back to back
without stopping; paid gates when funds arrive (2–3 days).

**Done:** `ActingMode` (dry_run / background / drive / guide) owned by the app (`GuardState`, `ModeSettings`, Mode
submenu, Drive opt-in, `VOXOS_ACTING_MODE`), enforced in `ActionExecutor.admit` and `FastResponder`; `mode.state`
→ `BrainServer.acting_mode`; brain show-only runs (`ActionLoop.show`, `TaskRunner._show_plan`, fast path described);
new codes `mode_refused`, `dry_run`, `busy` stop the task; Background clicks put the pointer back; `SecureMask`
(password fields black in vision frames, focused fails closed); `KeyboardLayout` (layout-aware `key_combo`);
`ActingLock` (one acting VoxOS per Mac).

**Results (free tests only):** `make check` exit 0 (brain 648 + 23 skipped, runner 62, Swift all green); live bench
`GuardLiveTests` 3/3 twice. Details: docs/phase-reports/PHASE_M4.md.

**Bugs/findings:** pid-routed mouse clicks never reached a SwiftUI button on macOS 27 (5 variants) → A7 changed to
"pointer put back" (ADR-0030 §4). My first test plans were invalid (finished plans need goal_check).

**Lessons / gotchas**
- Live pointer checks are meaningless while the user uses the Mac: hands off, or read only the click's effect.
- `perceive(reveal=True)` scrolls web pages: never in show-only runs.

**Not verified (carried forward):** paid gate (safety + agent suites per mode); vision mask on a real web password
field; Guide drawings; Settings page for modes; `vision.secure_focus` → handoff; everything carried from S24.

---

## M6 — 2026-12-18 — Reach: MCP server, per-app notes, doctor and report (ADR-0031)
**User decisions:** keep going through the free stages; the user reported Chromium asking for keychain access many
times (it was the headless test Chromium: fixed with a mock keychain).

**Done:** M4 gate review → fixes (`400cd49`: Guide stopped on the first mouse move via `task.update` arming,
acting lock release + fail closed, docs corrected, ADR-0030 back to Proposed). Control socket (`control.py`), MCP
server on the official SDK 2.3.0 (`mcp_server.py`, extra `mcp`), per-app notes (`memory/app_notes.py`, planner
`<app_notes>`), `doctor`/`report` (`doctor.py`) + app `readiness.json`, CLI `mcp|notes|doctor|report`.

**Results (free tests only):** `make check` exit 0 (brain 676 + 23 skipped, runner 62, Swift green). Details:
docs/phase-reports/PHASE_M6.md.

**Lessons / gotchas**
- MCP's latest revision (2026-07-28) has no `initialize`; the SDK handles old and new: don't hand-roll MCP.
- macOS unix socket paths ≤ 104 bytes (pytest tmp paths are too long).
- The repo's Python line limit is 110: wrap docstrings at ~105.

**Not verified (carried forward):** a real MCP client end to end; History clocks (A14); notes UI; "Copy a report"
in the app; Apple speech fallback (needs the user's OK); M5 blocked on the Rust toolchain; all paid gates.

---

## M1 — 2026-12-18 — Streamed planner (ADR-0032)
**Done:** M6 gate review → fixes (`d76c789`: control socket off by default, the user allows each agent task in the
app, bundle_id required, own tasks only, audit, live-socket guard, start race, notes scope/sanitizer, doctor
without Keychain values). M1: `ReplyStream`, `OpenRouterLLM.stream_json` (OpenRouter SSE checked in its docs),
`Planner.plan(on_first_step=)`, early start of step 0 in `TaskRunner` (non-press, low risk, typed, acting mode,
not the last step), consumption/settling so a step never runs twice; flag `[flags] streamed_planner` (off).

**Results (free only):** offline bench (stand-in model): first action 4489 → 2806 ms p50, done unchanged.
`make check` exit 0. Details: docs/phase-reports/PHASE_M1.md.

**Lessons:** streaming the strict JSON plan helps the first visible action, not the total; total time needs shorter
plans or faster models (M2). The test selector fake `laya_picks(x)` disagrees with any other target: use
`laya_agrees()` for multi-target plans.

**Not verified (carried forward):** everything paid (latency, safety, accuracy with the flag on); CI bench wiring.

---

## M2 — 2026-12-18 — Any model, optional Laya (ADR-0033)
**Done:** model catalog + `models [--use]`, bake-off script and `picks` rules, reports record models and suite size;
`providers.selector = auto|laya|none`, `fast_allow` in the gate; Keychain keys handed over at launch
(`KeyHandover.swift` → `adopt_handed_keys`); audit log keeps VoxOS's own ids whole (`b5e1f28`).

**Results (free only):** brain 763 passed with Laya, 759 without; everything else in `make check` passed. No paid run.
Details: docs/phase-reports/PHASE_M2.md.

**Lessons / gotchas**
- An intermittent failure was a real bug: random hex ids can look like phone numbers to the redaction.
- OpenRouter's list has `:batch` entries (asynchronous) and `~` aliases (floating): neither can be a planner.
- The steps of `make check` don't depend on each other: run them at the same time (about 25 s in all).

**Not verified (carried forward):** bake-off, safety and accuracy without Laya; Keychain hand-over in the running app;
direct vendor keys (not built); everything carried from M1.

---

## M7 — 2026-12-18 — Packaging (ADR-0034)
**Done:** `build_release.sh` (standalone Python + hash-locked brain in the app, compiled, stripped of build paths,
signed inside out with the hardened runtime, DMG, CycloneDX SBOM, SHA256SUMS), `verify_release.sh`, `install.sh`,
the app prefers its bundled brain (`-I -B -u`), `release.yml` (draft on tag), `security.yml`, CI actions pinned.

**Results (free):** verify 8/8 checks with "VoxOS Dev" and ad hoc signing; install.sh installs and refuses a wrong
checksum; zizmor clean; pip-audit clean. Details: docs/phase-reports/PHASE_M7.md.

**Lessons / gotchas**
- A build leaks the builder's paths in many places (see ADR-0034 §2): keep `verify_release.sh` strict.
- `codesign -dv` prints no Authority: use `-dvv`.
- The permission check refuses `rm -rf "$VAR"/…`: write `"${VAR:?}"`.

**Not verified (carried forward):** fresh-user install, notarization, Sparkle, the workflows on GitHub (not pushed),
the app's Keychain hand-over live, everything carried from M2.
