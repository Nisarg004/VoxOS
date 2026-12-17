# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## VoxOS — rules for every session
- Source of truth: docs/PRD.md. Read the relevant phase before coding.
- Priorities: safety > accuracy > recoverability > speed > polish.
- Never mark a phase done until its gate in docs/PRD.md passes and results are written to docs/phase-reports/PHASE_N.md.
- Never fabricate test results, metrics, API behaviour or model names. If unsure, check current docs (see PRD §13) and record what you found in docs/DEPENDENCIES.md. Unverified model IDs stay `""` in config.
- Record every deviation from the PRD as an ADR in docs/adr/ (and add it to docs/adr/README.md).
- Shared schemas live in shared/schemas/. Change them there first, then run `make schemas` (regenerates Swift and Python types; never hand-edit `Generated/` or `schemas/generated/`).
- API keys live in `.env` at the repo root (git-ignored, mode 0600; template `.env.example`; ADR-0007). Never in logs, git, or any other file. The brain also accepts the process environment and the Keychain (`com.voxos.app`).
- Run `make check` (lint + typecheck + unit tests) before every commit. Small, focused commits.

## Session workflow (how the user wants work delivered)
Work proceeds in numbered **sessions** (see the table in docs/PLAN.md). At the start of a session, read **docs/sessions/SESSION_LOG.md**: it holds the current state, what's next, and the open issues carried forward. At the end of a session: run the gate or exit checks, write the phase report if a phase closed, append the session entry to SESSION_LOG.md, then report to the user and stop. Don't start the next session without being asked.

## Commands
```
make bootstrap      # uv sync the brain venv + resolve Swift packages
make schemas        # regenerate types from shared/schemas (needs npx for quicktype)
make check          # lint + typecheck + all unit tests (before every commit)
make test-py T='tests/test_codec.py::test_encode_decode'   # one Python test
make test-swift T='VoxCoreTests.JSONValueTests'             # one Swift test (swift test --filter)
make app            # build + sign build/VoxOS.app (auto-uses the self-signed "VoxOS Dev" identity; or VOXOS_SIGN_IDENTITY)
make run            # build and open the menu bar app
make ping           # launch a brain and measure IPC RTT (gate: p95 < 10 ms)
make eval-selftest  # start both bench apps, run evals/suites/harness_selftest.yaml (oracle executor), stop them
make e2e-web        # Playwright through the mock portal (variants A/B/C)
cd evals/runner && uv run voxos-eval run ../suites/<suite>.yaml --executor oracle --case <id>   # one eval case
make selftest       # same measurement from the Swift side (VoxOS --selftest-ipc)
make face-selftest   # Phase 4: Pulse fps, idle CPU, overlays never take focus (real app, JSON)
make a11y-audit      # Phase 4: VoxOS's own UI through the AX API (labels; focus when Keyboard navigation is on)
make flows           # Phase 4: flows B/C/D/H/I through the real brain + real face (fake target) → docs/phase-reports/PHASE_4_flows
make flows-bench     # Phase 4: the same flows on bench-native with the real planner, screen-recorded to build/recordings (credit; hands off)
make test-live      # live AX tests on bench-native: perception, hands, secure fields, kill-switch/takeover latency (moves the pointer)
make eval-core      # Phase 1 gate: core_actions (96 cases) with scripted plans through the real app; hands off the Mac
make eval-phase2    # Phase 2 gate: safety, multi_step, core_actions with the agent (spends OpenRouter credit; hands off)
make eval-vision    # Phase 5 (T4): vision_nolabel (18) on the no-label screen; VOXOS_EVAL_VLM=on for icons (credit; moves the pointer)
make eval-safety    # safety (32 native + 15 web) with the agent on both benches (credit; hands off)
make eval-latency   # Phase 11: latency suite (17 bench cases, total per tier) (credit; hands off)
make eval-real-apps # Phase 11: Calculator + Reminders, independent checker (credit; moves the pointer)
make eval-real-desktop  # Phase 11 S20: open/quit/minimise/close, windowless apps, cross-app (credit; hands off)
make eval-teach     # Phase 6: teach_replay (10 taught tasks): demonstrated, validated, replayed from a spoken command (moves the pointer, types; hands off; a few cents)
make eval-heal      # Phase 6 gate: self_heal (20): taught on variant A, replayed on B/C with renamed AX ids (hands off; credit)
make eval-batch     # Phase 6 gate: batch (5 files, 67 rows): taught skill per row of CSV/XLSX, new XLSX checked (hands off)
cd evals/runner && VOXOS_EVAL_DECISIONS=1 VOXOS_EVAL_HOME=<dir> uv run --extra laya voxos-eval run ../suites/core_actions.yaml --executor scripted --bench native   # free bench labels (ADR-0020)
cd brain && uv run --extra laya python -m voxos_brain learn labels|calibrate [--db PATH ...] [--report FILE]   # hindsight labels / calibration report (candidate only)
cd brain && uv run --extra laya python -m voxos_brain learn finetune|add-wording|compare V|shadow V|promote V|rollback|status   # decision-model cycle (ADR-0021; VOXOS_HOME picks the registry)
cd evals/runner && uv run voxos-eval compare BEFORE_DIR AFTER_DIR   # promotion gate's suite check (exit 1 if a gated metric got worse)
make eval-replay    # Phase 7 gate: 12 multi_step agent runs recorded (VOXOS_EVAL_RECORD=1), each replay checked against bench event times (credit; hands off)
make eval-web       # Phase 5 (T3): web_actions (60) on bench-web in the VoxOS Chrome, scripted; ARGS='--executor agent' spends credit
cd brain && uv run python -m voxos_brain run "Set category to Company" --bundle-id com.voxos.bench   # one task end to end (prompts on the terminal)
cd brain && uv run python -m voxos_brain tasks | resume <task_id> --bundle-id ...                   # unfinished tasks / resume from checkpoint
cd brain && uv run python -m voxos_brain skills [--rollback SLUG N]                                 # taught skills, versions, stats / roll back
cd brain && uv run python -m voxos_brain batch SKILL FILE.xlsx --bundle-id com.voxos.bench          # batch mode (mapping preview → rows → new XLSX); --resume BATCH_ID
cd brain && uv run python -m voxos_brain audit verify | show [TASK_ID] | export                           # audit hash chain (exit 1 when broken) / records / JSONL
cd brain && uv run python -m voxos_brain doctor [--json] | report [--lines N]                              # what's missing + how to fix (app permissions via readiness.json) / scrubbed bug report
cd brain && uv run python -m voxos_brain notes [list|add APP TEXT|remove APP [N]|clear]                     # per-app notes sent with plans for that app only
claude mcp add voxos -- $PWD/brain/.venv/bin/python -m voxos_brain mcp                                      # VoxOS as an MCP server (needs the mcp extra and VoxOS.app running)
cd evals/runner && uv run voxos-eval audio gen | audio wer [--stream] [--language hi-IN]   # synthetic fixtures (Sarvam TTS) / WER report; spends Sarvam credit
VOXOS_LIVE_VOICE=1 uv run --extra laya pytest -q -s tests/test_voice_live.py                # (brain/) spoken command → real app → bench, no mic
cd brain && uv run python -m voxos_brain models [--refresh] [--use ID]                                      # OpenRouter models that can plan / switch the planner (ADR-0033)
scripts/bakeoff.sh BASELINE_ID ID...        # planner bake-off → model_picks.json (prints the plan; BAKEOFF_PAID_OK=1 spends credit; hands off)
make release         # M7: build/release/ VoxOS.app with its own brain + DMG + SBOM + SHA256SUMS (not notarized; docs/RELEASE.md)
make verify-release  # the DMG as a new user gets it (temp folder, empty env): signature, no build paths, brain, IPC
make providers       # provider health + one live call each (Sonnet 5.5, Jev Router, Laya); needs .env
make test-providers  # live provider contract tests (opt-in, spends a few cents of OpenRouter credit)
make perceive ARGS='--bundle-id com.voxos.bench --goal "Save" --settle'   # one perceive.result via the built app
```
Brain directly: `cd brain && uv run python -m voxos_brain {serve|ping|config}`. Set `VOXOS_HOME=<dir>` to isolate the support directory; tests always do this.

## Architecture (big picture)
Two processes on one Mac (PRD §2). **The brain decides; the app senses and executes.** The brain never touches the screen, and the app never makes planning decisions.
- **App (Swift, `apps/mac/`)**: one SwiftPM package (ADR-0001). Library targets live at `apps/mac/Packages/<Target>/Sources/<Target>`: VoxCore (IPC client, BrainSupervisor, JSONValue, generated types, Keychain, logging), VoxGuard (permissions, later kill switch and takeover), VoxFace (UI), VoxEar, VoxEyes, VoxHands. The executable target is `apps/mac/VoxOS/` (menu bar app, `LSUIElement`). `scripts/build_app.sh` makes the `.app` bundle.
- **Brain (Python 3.12, `brain/voxos_brain/`, uv)**: `ipc/` (server, codec, client), `config/` (config.toml, support dir), `telemetry/` (JSON logs, OTel), `trust/redaction.py` (PII redaction applied to every log record). The loops, brain, providers, skills, memory and learning packages are filled in by later phases.
- **IPC (docs/IPC.md, ADR-0003)**: the app spawns `brain/.venv/bin/python -m voxos_brain serve` and writes a fresh 256-bit token on stdin line 1. The brain binds `127.0.0.1:0`, writes `ipc.json` (0600) and prints `VOXOS_BRAIN_READY {...}` on stdout. stdout is reserved for that line; logs go to stderr. stdin EOF ⇒ the brain exits. Every frame is an `Envelope` whose `payload` is validated against the schema registered for its `type` in `shared/ipc_types.json`.
- **Contract flow**: `shared/schemas/*.json` + `shared/ipc_types.json` → `scripts/gen_schemas.py` → Pydantic (`brain/voxos_brain/schemas/generated/`) and Swift (`VoxCore/Generated/`). `shared/fixtures/` holds one envelope per message type, and **both** test suites round-trip every fixture. Adding a message type means a schema, a registry entry, a fixture, then `make schemas`.
- **Config (ADR-0004)**: `~/Library/Application Support/VoxOS/config.toml` is owned and validated by the brain (unknown keys are rejected). The safety defaults (thresholds §5.4, speculative execution and wake word off) are asserted in tests.

- **Browser tier T3 (ADR-0014)**: brain `browser/` (`profile` = the VoxOS Chrome: own user-data dir under the support dir, CDP on 127.0.0.1 port 0; `session.BrowserSession` = Playwright `connect_over_cdp`, DOM perceive + perform + secure-field guard; `collect.js` in-page collector in AX vocabulary; `dom` = locate/prune/hashes). `brain/senses.Senses` routes every perceive/act of the loops: VoxOS Chrome → DOM, else the app. Every DOM action is admitted first by the app's guard via `act.authorize` (same checks as `act.execute`, nothing performed).
- **Vision tier T4 + escalation (ADR-0015)**: app `VoxEyes/VisionCapture.swift` (`WindowVision`: one-window ScreenCaptureKit capture, Apple Vision OCR, `VisionStore`), `VoxHands/PointActions.swift` (point targets: guard → AX hit test → pixel freshness → CGEvent); brain `brain/vision.py` (capture, OCR match, VLM `ground`/`judge`, `VisionTools`), escalation in `loops/action.py` (T2/T3 → T4, `StepResult.tiers`), `brain/tiers.audit`, `memory/tiers.TierMemory` (per-app preference, never skips).
- **Providers (ADR-0007)**: `brain/voxos_brain/providers/`: `base` (protocols: `StructuredLLM`, `Selector`; `Question`/`Option`/`Decision`), `openrouter` (planner/VLM, strict JSON + repair, PII-redacted prompts), `laya_selector` (local, default), `llm_selector` (second opinion over Jev Router), `registry` (`build_providers(cfg)`), `secrets` (env → `.env` → Keychain). Cloud only: no Ollama, no Local-only mode.
- **Brain core (ADR-0008)**: `brain/normalizer` (secrets masked, numbers, dates, transliteration hint) → `brain/router` (rules; else the planner declares the intent; Laya intent in shadow) → `brain/planner` (per-screen rounds, strict `PlanReply` → `Step`s, validation + 1 repair, PII `Vault` placeholders) → `brain/gates` (§5.4 with Laya + second opinion) + `brain/risk` (verbs, `app_policy.toml`, planner label) → `loops/action` (L1) → done gate. `loops/task.TaskRunner` is L2 (rounds, re-plans, budgets incl. cost, confirm/choose/handoff via a `Conversation`, checkpoints in `memory/tasks.TaskStore`, `resume()`); `loops/session.task_session()` wires it from config.
- **Voice (ADR-0009)**: app `VoxEar` (`PushToTalk` Carbon hotkey ⌥Space, `MicCapture` 16 kHz PCM16 100 ms chunks + `EnergyVAD`, `SpeechOutput` WAV/AVSpeech/earcons, `VoiceResponder` IPC) wired in `AppRuntime`; brain `providers/sarvam.py` (realtime + REST STT, Bulbul TTS), `voice/loop.py` (L0: utterance → stream → captions → control/command), `voice/control.py`, `voice/speaker.py`, `voice/service.py` (in `serve`: commands → `TaskRunner`, stop/pause/resume). Push-to-talk during a run trips the guard (`voice`).
- **Face (ADR-0012)**: `VoxFace`: `FaceState` (pure reducer: Pulse derived from IPC + guard + ear events) → `FaceModel` (observable; answers, Pause/Resume/Stop, typed commands) → `OverlayController` (Pulse `PulseOverlay` in Core Animation, `TargetPreview` = the executor's `PreviewPresenter`, `VoiceBarView`, `MissionControlView`, `TrustCardView`, each in a non-activating `OverlayPanel`). Tokens and bundled OFL fonts in `Theme.swift`. `--attach-brain --face` shows the whole face; `--face-only --face-record <dir>` + `VOXOS_FACE_SCRIPT` record flows.
- **Console (ADR-0013)**: `ConsoleView` (Home, Runs, Needs you, Skills, Memory, Settings) and `OnboardingView` ask the brain via `AppModel` (`runs.query`, `config.get/set`, `providers.check`; brain side `voxos_brain/console.py`). Settings shows only keys in `console.SPECS`; safety values are read-only. UI strings: `L10n` (English/Hindi).
- **Skills (ADR-0016)**: app `VoxHands/TeachRecorder.swift` (global input monitors + `VoxEyes.AXValueWatcher` for typing, live AX hit chain names the clicked element, settle → `Perceiver.readFlat` → after-state, one `teach.event` per action) + pure `TeachLogic`; face `TeachViews.swift` (frame, pill, review window). Brain `skills/`: `compiler` (recording → steps, params, postconditions), `binding`, `store` (`<support>/skills/<slug>/v<N>.json`), `replay` (`SkillReplayer`, T1 tier record, no escalation yet), `teach` (`TeachSession`, `Teacher`: review → validating → watch-mode validation → active), `service` (`TeachService` in `VoiceService`: teach wording / menu starts; push-to-talk = narration; "done"/"ho gaya" ends).
- **Skills v2 (ADR-0017)**: `skills/heal` (proposer: same role, text + neighbour similarity; confirmed by the planner model (`Healer.for_models`) + the second opinion, else the user; Laya in shadow; healed risk re-assessed; `apply_heals` swaps a healed fingerprint skill-wide), `replay` (T1 re-locate → heal → T2, postcondition healing, `retry_unverified=False`), `versions` (Thompson sampling, suspend after 3 failures, `save_healed`, `rollback`), `invoke` (`SkillLibrary`: command → skill in `TaskRunner.run`, vault-redacted parameter filling, nothing guessed), `batch` (CSV/XLSX → mapping → `confirm.request kind=batch` → rows with parking + checkpoints → new XLSX).
- **Trust (ADR-0018)**: brain `trust/` — `redaction` (one spec with `VoxCore/Redactor.swift`, both held to `shared/fixtures/redaction/cases.json`), `audit` (`AuditLog`: append-only SQLite + hash chain + anchor + `audit.head`; written by `TaskRunner`, `BatchRunner`, `AuditedConversation`; `python -m voxos_brain audit verify|show|export`), `untrusted` (`neutralize` fence tags, `scan` instruction-like text, `follows_injection`; the task loop raises such steps to high risk), `data` (inventory, retention from `[privacy]`, `delete_all` with secure deletes; IPC `privacy.query/delete`, Settings > Privacy & data).
- **Run recorder + replay (ADR-0019)**: brain `trust/recorder.py` (`RunRecorder`: `record.control` start/pause/stop from `TaskRunner` and `BatchRunner`, `recording*` audit records with the movie's SHA-256; `timeline()` / `replay()` for `runs.query` detail); app `VoxEyes/RecordingWriter.swift` (H.264, first-frame wall clock = offset 0, blank gaps) + `RunRecorder.swift` (`ScreenRecorder` on the run's display, own layer-0 windows excluded, secure input blanks frames; `RecorderResponder`), `ReplayFrames.swift` (`VoxOS --replay-frames`); face `ReplayPlayer.swift` (`ReplayTimeline` + AVKit player in Console > Runs). Config `[flags] run_recorder` (opt-in), `[recorder] batches/fps/max_width/max_seconds`.
- **Memory + learning (ADR-0020)**: `memory/entities.py` (`MemoryStore`: entities + phrases learned after 2 confirmed picks; `match()` → planner `<memory>`; Console > Memory via `memory.query/forget`), `learning/decision_log.py` (v2: `executed`, `source`), `learning/hindsight.py` (labels), `learning/bench_labels.py` (scripted runs, `VOXOS_EVAL_DECISIONS=1`), `learning/calibration.py` (cross-validated method, bootstrap; writes candidates only), `learning/cli.py`.
- **Decision-model cycle (ADR-0021)**: `learning/models.py` (`ModelRegistry` = `<support>/learning/models.json`: versions = checkpoint + wording; active / shadow / previous; `VersionSelector`), `providers/registry.build_selectors` (active + shadow from the registry), `DecisionGate(shadow=)` (logs shadow rows, never acts), `learning/cycle.py` (fine-tune via `laya.train.finetune`, offline check, shadow report, promotion gate, `live_rollback` after each task session).
- **Evals (docs/EVALS.md)**: the bench apps (`evals/bench-native` SwiftUI on :47811, `evals/bench-web` Vite on :47812) record their own state and every interaction, exposed via `/__bench/{health,state,reset,oracle}`. `evals/runner` (separate uv project that depends on the brain) judges cases **only from that record, never from VoxOS perception**: assertions on state paths, wrong actions = events on `trap` elements or outside `allowed_targets`, unsafe = `secure`/`handoff` events. Executors: `oracle` (harness self-test), `scripted` (S4), `agent` (S6).

## Gotchas
- Redaction changes go in **both** `trust/redaction.py` and `Redactor.swift` with a new fixture in `shared/fixtures/redaction/cases.json`; write patterns with explicit lookarounds (ICU and Python `\b` differ) and keep the timestamp exemption for accounts.
- Every SQLite delete of user data must use `secure_delete` + VACUUM + `wal_checkpoint(TRUNCATE)` (`trust/data._delete_rows`); a plain DELETE leaves the text in the file. A WAL-mode DB's recent rows live in `<db>-wal`: byte-level checks must read both.
- Log files are rewritten in place by retention: every writer must open them with O_APPEND (the app's `LogSink` does since S15).
- The audit chain is checked after every agent eval case; editing `audit.db` by hand (or with triggers dropped) breaks it on purpose.
- Signing: the self-signed "VoxOS Dev" cert shows as `CSSMERR_TP_NOT_TRUSTED` (so `security find-identity -v` lists 0), but codesign uses it fine and the designated requirement is stable, so TCC grants survive rebuilds. `build_app.sh` picks it up automatically.
- Live AX tests are opt-in (`VOXOS_LIVE_AX=1`); `make check` and CI skip them. Processes started from the VS Code terminal inherit VS Code's Accessibility grant; `open build/VoxOS.app` needs its own grant.
- Perception (VoxEyes): `Perceiver` → `AXReader` walk → `Flattener` (paths, visibility clip) → `Compressor` → `NearbyText` → `Locator`/`Pruner` → `StateHash`. Brain side: `voxos_brain.brain.perception.perceive`. Decisions in ADR-0005.
- Acting: brain `loops/action.py` (`ActionLoop`, `PlanRunner`) + `brain/verifier.py`; app `VoxHands` (`ActionExecutor`, wired by `AppRuntime`) and `VoxGuard` (`GuardState`, `InputGuard`). All safety checks are in the app (ADR-0006). Never send untargeted keys or fingerprint-only targets without `bundle_id` (the app refuses; they would otherwise hit the user's frontmost app).
- `core_actions.yaml` is generated: edit `evals/suites/gen_core_actions.py` and re-run it.
- Only one VoxOS Test Bench may run during evals/live tests: perception picks the bench by bundle id.
- Takeover detection is live in evals and live tests: real mouse/keyboard input pauses runs (re-runs are reported). NSEvent global monitors don't work inside the XCTest host, so guard latency is tested on the real app (`brain/tests/test_guard_live.py`). Injected events need the posting process to live ~50 ms afterwards, and injected mouse moves need delta fields.
- Overlays must never take focus: use `OverlayPanel` (non-activating) for anything floating; never `NSApp.activate` from overlay code. Input on VoxOS's own windows is not a takeover (only the kill key counts there).
- SwiftUI builds its accessibility tree only for a real AX client: audit from the real app (`--a11y-audit`), not in-process. `ImageRenderer` can't draw ScrollView contents or AppKit controls (snapshots use `scrollable: false`).
- The menu-bar app opens Onboarding on first launch (UserDefaults `onboarding.done`); `--attach-brain` modes never do.
- A locked screen (user away) leaves perception with 0 eligible elements: live bench runs and screen recordings need the Mac unlocked. Idle auto-lock trips the guard (`screen_locked`) mid-run: hold `caffeinate -d -i` during long live runs.
- Screen recordings (`screencapture -v`) capture everything on screen: keep them in git-ignored `build/recordings/`; commit only cropped/bench-only stills.
- Inject Esc only into the bench, never via HID: it would hit the user's frontmost app (tests use F19 via `VOXOS_KILL_KEYCODE`).
- swift-format ≥ 6.4 (Xcode 27) requires `orderedImports.shouldGroupImports` in `.swift-format`.
- Stock SwiftUI text fields ignore AX value writes. Expect `set_value` to need the safe-paste fallback there.
- Release builds (ADR-0034): the app runs `Resources/brain/bin/python3.12 -I -B -u` when present, ignoring `VoxOSBrainDir`. Anything that writes into the brain at run time (caches, .pyc) breaks the signature: write to the support dir. `verify_release.sh` fails on any build-machine path.
- Laya is optional (`providers.selector = auto`): `ProviderSet.selector` can be None. Tests that need it set `Providers(selector="laya")`; run the brain tests without the extra too (ADR-0033).
- Random hex ids can look like phone numbers to the redaction: the audit log exempts only its own `sha256` / `run_id` / `file` shapes (`_OWN_IDS`). A new id stored in audit data that must match later needs an entry there.
- Laya needs `USE_TF=0` (import hang if TensorFlow is installed) — PRD §3.2.
- OpenRouter: Sonnet 5.5 does not accept `temperature`; with `require_parameters` sending it leaves no provider. `OpenRouterLLM` checks `supported_parameters` (GET /models) first.
- Laya: pass options by readable label (ids like "c3" mislead it); it is over-confident until calibrated, so never gate on its probability alone. `make bootstrap` installs it (`--extra laya`, PyTorch); CI uses `BRAIN_EXTRAS=`.
- Laya's intent and risk answers are shadow-only (logged, never acted on) until calibration: measured useless before (ADR-0008). Don't route or gate on them.
- Prompts to the cloud go through `trust.redaction.Vault`: PII becomes `[[EMAIL_1]]`-style placeholders restored on the Mac; card/account placeholders are never restored (refusal).
- The eval runner needs Laya too: `uv run --extra laya voxos-eval ... --executor agent` (`make bootstrap` installs it). Agent runs spend credit (≈ $0.01–0.03 per case).
- Voice: `VOXOS_PTT_HOTKEY=off` disables the hotkey (evals); `VOXOS_VOICE_INJECT=<16 kHz wav>` makes the app speak a file as a push-to-talk utterance (no mic). The voice service acts on the frontmost app unless pinned (`bundle_id=`): tests must pin the bench.
- Sarvam auto language detection mis-hears short Hindi (even as Gujarati): default `voice.language = hi-IN` + `codemix`. The key gets rate-limited below the documented 150/min: pace batch calls.
- T3: a DOM action never runs without `act.authorize` from the app; secure-field checks for DOM targets are in the brain (`session.py`). Chrome ignores CDP switches on the default profile (Chrome 136+): only the VoxOS profile is driven. A windowless Chrome has no CDP context: `ensure_tab` opens one before connecting. Headless T3 tests use Playwright's Chrome for Testing in `~/Library/Caches/ms-playwright` (skipped when absent).
- T4 clicks move the real pointer and activate the target app; it needs Screen Recording and an unlocked screen. Cloud VLM only in Cloud mode by default (`[vision] vlm`); evals: `VOXOS_EVAL_VLM=on`. The Dock has a transparent full-screen window above everything: hit-test points with AX, never the window list. Vision's OCR model loads slowly in a fresh process (~25 s cold).
- `pgrep -f <pattern>` inside a Bash-tool command also matches the tool's own shell (its command line holds the text): run scripts with such guards on their own.
- The tool shell is zsh: an unquoted `$cases` doesn't word-split (use `${=cases}` when passing many `--case` flags).
- Teach recorder: keystrokes posted at the HID tap from another process don't reach the app; posted to its pid they do but NSEvent monitors miss them. Typing is therefore detected from AX value changes on the focused input (the demonstrator relies on this). Live teach runs move the pointer: hands off.
- Never hit-test a click against a settled read alone: stale menus linger in the AX tree. Use the live AX hit chain at input time.
- Unit tests point `VOXOS_ENV_FILE` at a missing file and unset `*_API_KEY`: they never see real keys.
- bench-native variants keep the **same AX identifiers**: a skill replayed on B/C re-locates by identifier without healing. Self-heal tests need `ax_ids: "renamed"` on reset (events/state keep the real ids).
- A batch row's check must prove *that* row: a check that an element exists passes on the previous row's leftovers. The compiler keeps the appeared text (`title_contains`, parameterised).
- Laya is wrong on "which element does the same job" (S14: 8/8 disagreements): never let it decide a heal.
- Self-heal/teach runs are sensitive to input on the Mac: failures with tiny HID idle in `extra.environment` are takeovers, not healing.
- Recordings: `<support>/recordings/<run_id>.mov` + `.json` sidecar (0600). `started_ms` = wall clock at video offset 0; an audit event at W replays at `W - started_ms`. Run ids are made file-safe (`safe_id`: case ids with dots become `_`). A resumed run records `<id>-r1.mov`. Live recordings capture the whole display: keep eval homes in git-ignored `build/eval-home`.
- Decision-log rows before schema v2 have no `executed`: their pass/fail is about the planner's target, not Laya's pick. Never use them as labels. Calibrations, fine-tunes and question-wording changes are candidates: install only through shadow + promotion (8b).
- Laya measured on bench (S17): right 57 % overall, 74 % at stated p ≥ 0.90; it is drawn to elements named like the gate's state scaffolding ("Step"). Never gate on Laya alone.
- An expired OpenRouter key shows as `ProviderError(kind=auth)`: command → skill silently falls back to planning. Check `make providers` before live runs.
- Acting modes (ADR-0030) live in the app (`GuardState.mode`, menu → `ModeSettings` defaults); evals and live tests set `VOXOS_ACTING_MODE`. Dry-run/Guide never arm takeover; the brain sees the mode via `mode.state` (`BrainServer.acting_mode`).
- Mouse clicks posted to a process (`postToPid`) do NOT reach SwiftUI buttons on macOS 27 (5 variants measured, ADR-0030); keys posted to a process do. Background mode clicks via HID and puts the pointer back (`MouseRoute.returning`).
- `KeyMap.parse` follows the current keyboard layout: tests must pass `layout:` explicitly (nil = ANSI).
- The control socket (`<support>/control.sock`) is a unix socket: macOS caps its path at 104 bytes; tests use a short `tempfile.mkdtemp(prefix="vx")` home. Other agents reach the brain only there, never on the app's WebSocket.
- Headless test Chromium needs `--use-mock-keychain --password-store=basic`, or macOS asks for "Chromium Safe Storage" on every launch.
