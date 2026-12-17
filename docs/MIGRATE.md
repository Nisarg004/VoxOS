# MIGRATE.md: what VoxOS takes from Freefall, what it keeps, and where Rust fits

Written 2026-12-18. Freefall (github.com/walidboulanouar/freefall, MIT) was read end to end at commit `301ada2`
(2026-12-17): the Python brain (`src/freefall/`, ~27k lines, 110 files), the Swift Mac app (`app/Sources/`), the
Rust Windows/Linux clients (`clients/`), the Rust copies of brain logic (`clients/brain/`), the protocol
(`protocol/`), CI and release workflows (`.github/workflows/`), benchmarks and docs. VoxOS was read at `7f664c2`.
Decisions taken with the user are recorded in [ADR-0029](adr/0029-direction-after-freefall-review.md).

Freefall paths below are relative to that repo at `301ada2`; VoxOS paths are relative to this repo.

---

## 1. Verdict

**Freefall is not better than VoxOS overall. It is better in three areas, and all three can be adopted.**

- **VoxOS is ahead on everyday commands and trust:** commands compiled straight to app actions with no model call
  (spoken command → done p50 227 ms, measured on real apps, S24), a check after every step, evals judged only from the
  benchmark apps' own records, a hash-chained audit log, PII placeholders before any prompt, prompt-injection defence,
  teach/heal/batch, run recording, memory, resumable tasks, and Hindi/Hinglish voice.
- **Freefall is ahead on:**
  1. **The planner path.** The model streams one command per line, and each line runs as soon as it is complete. Quick
     judgments go to a cheap decision model, the provider is warmed while the user talks, and risk checks run during
     the stream. *Measured* (their `src/freefall/model_picks.json`, 30 runs on their fixture app): median task
     3.4 s (Haiku 5.5 via OpenRouter) to 3.8 s, about **$0.0013 per task**, 87 % success, 100 % of their safety
     checks. VoxOS's planner path: **~5.5 s p50** (`latency` suite) and **$0.01–0.03 per case** (Sonnet 5.5 + Jev).
  2. **Reach.** Any model (`vendor:model`), local speech-to-text, an MCP server for other agents, a realtime Live
     mode, a Guide mode that points and never acts, and Windows/Linux previews.
  3. **Shipping.** A DMG with the brain bundled, a one-line installer checked by SHA-256, an updater with a signed
     manifest, release CI (DMG, MSI, AppImage, SBOM, SHA256SUMS), and supply-chain CI (gitleaks, pip-audit,
     cargo-deny, CodeQL, scorecard, zizmor), with every dependency pinned.

**Caution on their numbers:** every table in Freefall's `BENCHMARKS.md` is a *simulation*: speech-to-text, the model
(1,200 ms to first token) and the decider (400 ms) are stand-ins, and the app is simulated. Only
`model_picks.json` comes from real model runs. Do not quote their simulated tables against our real-app numbers.

**Plan:** keep the VoxOS core, adopt their planner path, reach and shipping (§3–§4), add a targeted Rust core (§5),
and launch on macOS first (§6).

---

## 2. Keep, adopt, skip

### Keep: where VoxOS is better (do not trade these away)
| VoxOS | Why it beats Freefall | Where |
|---|---|---|
| T0: commands compiled to direct app actions (menus, AppleScript adapters, EventKit, Launch Services) | 91/100 everyday commands with no model, 0 wrong. Freefall's instant grammar only covers scroll, tabs, zoom, keys, "type", "open". | `apps/mac/Packages/VoxHands/Sources/VoxHands/Fast`, ADR-0022–0027 |
| AX-first perception with tiers T0–T4 and escalation | Acts on named elements, not guessed pixels: 0 wrong apps in 815 phrasings; vision only as the last tier | `brain/voxos_brain/brain/{perception,tiers,vision}.py`, `VoxEyes` |
| A postcondition check after every step | Freefall only asks a decision model "is it done?" | `brain/voxos_brain/brain/verifier.py` |
| Evals judged from the bench apps' own records | Independent of what the agent believes; Freefall's fixture checks one label | `evals/` (docs/EVALS.md) |
| Hash-chained audit log, PII `Vault`, injection defence | Freefall scrubs keys from logs, nothing more | `brain/voxos_brain/trust/` |
| Teach once, self-healing skills, batch over CSV/XLSX | No equivalent in Freefall (they have only "routines" replay) | `brain/voxos_brain/skills/` |
| Run recorder + replay, memory, checkpoints + resume | No equivalent | `trust/recorder.py`, `memory/`, `loops/task.py` |
| Kill switch / takeover measured at 5.5 / 3.4 ms max | Freefall has Esc twice + takeover, not measured | `VoxGuard`, `brain/tests/test_guard_live.py` |
| Hindi / Hinglish (Sarvam), Hindi UI | Freefall: commands stay English | `voice/`, `L10n` |
| Two processes, schema-first IPC with generated Swift + Python types | Same idea as theirs (`protocol/freefall-protocol.v1.json`); keep ours | `shared/schemas`, `scripts/gen_schemas.py` |

### Skip: what not to copy
- **Planning from pixels.** Reading the AX tree is why our fast path is broad and wrong actions stay near 0.
- **Their looser safety defaults.** Only send/delete/pay/credentials ask, and Settings can turn confirmations off.
  Our §5.4 thresholds and the 0-unsafe gate stay.
- **A homemade updater.** PRD Phase 10 names Sparkle (EdDSA-signed appcast), which is standard and audited. Keep Sparkle.
- **Unsigned builds.** Freefall ships ad-hoc-signed DMGs ("Open Anyway"). VoxOS should launch with Developer ID +
  notarization (PRD Phase 10, F60). Not done yet (we sign with the self-signed "VoxOS Dev" identity), and it's an easy
  edge over them.
- **Early speech-to-text** (`audio/early.py`). Sarvam streaming already gives an STT final 110 ms p50 after release (S24).
- **Signing in with ChatGPT/Claude plans through their CLIs** (`providers/chatgpt.py`, `accounts.py`): not at launch.
  It depends on another vendor's terms; get a legal check first.

---

## 3. Architecture changes (most valuable first)

| # | Change | Take from (Freefall) | VoxOS files |
|---|---|---|---|
| **A1** | **Streamed planner.** The provider streams; the planner writes one step per line (a small line grammar or one JSON object per line); each complete line is validated against the `Step` schema, admitted and run while the model keeps writing; at most ~6 steps per turn, then a fresh perceive. A `StreamGuard` drops repeated or out-of-order chunks and stops the turn if a retried reply disagrees with steps already run. Steps are still verified one by one. | `brain/loop.py` (`_turn`, dispatcher queue), `brain/stream_guard.py`, `providers/base.py` (`Delta`), `brain/prompt.py` ("start with the single most useful command") | `brain/voxos_brain/brain/planner.py`, `providers/openrouter.py` (SSE; today non-streamed), `loops/task.py`, `loops/action.py` |
| **A2** | **Risk check during the stream.** Each step's risk check starts when its line arrives; the target preview shows while the gate decides, not after. | `brain/loop.py` (`_dispatch`, assessment tasks) | `brain/gates.py`, `brain/risk.py`, `VoxFace/TargetPreview.swift` |
| **A3** | **Gate tiers.** (1) hard deny rules → (2) `fast_allow`: no model call for clearly harmless steps (focus a named field, one plain line into an ordinary named text field, nothing held down) → (3) the decider, with a hard timeout → (4) an offline floor that is never laxer than the decider. Jev leaves the per-step path (SPEED_PLAN §4.8). | `safety/gate.py` (`fast_allow`, `floor`, `risk`), `decide/local.py`, `tests/test_gate_never_laxer.py` | `brain/voxos_brain/brain/gates.py` (today: Laya + Jev on medium/high risk and on disagreement) |
| **A4** | **Decider interface.** Typed, bounded questions (yes/no, pick one, score) with backends: a cloud decision API or structured output from any provider, offline rules, Laya (optional). | `decide/base.py`, `decide/structured.py`, `decide/local.py` | `providers/base.py` (`Selector`, `Question`, `Decision`), `providers/registry.py` |
| **A5** | **Any model.** `vendor:model` specs, thin httpx adapters (no vendor SDKs), a model catalog filtered to models that read images and call tools. The **default is picked by our own suites** (`core_actions`, `multi_step`, `safety`, `latency`): only models with 100 % on safety qualify; best accuracy wins, speed and cost break ties; written to `model_picks.json` with the date and git commit. Sonnet only on escalation. Users can bring their own key. | `providers/*`, `catalog.py`, `first_model.py`, `scripts/bench_report.py`, `app/Sources/FreefallCore/ModelPicks.swift` | `brain/voxos_brain/providers/`, `evals/runner` (new `bake-off` command), `config` |
| **A6** | **Warm-up when ⌥Space goes down.** Open the HTTPS connection to the planner and warm the prompt cache while the user talks (ADR-0028 chose no warm *socket* for Sarvam; this is the planner's connection). | `server/session.py` (`warm_provider`) | `voice/service.py`, `providers/openrouter.py` |
| **A7** | **Mouse input without moving the real pointer.** *(M4, measured: pid-routed mouse clicks did not reach a SwiftUI button on macOS 27 in 5 variants. Built instead: Accessibility first, and an unavoidable click puts the pointer straight back. ADR-0030.)* Keys already go to the target process (`EventSynth.swift`, `postToPid`). Mouse events for T4 go through the HID tap and move the pointer. Post them to the pid by default and fall back to HID only in an opt-in Drive mode. | `app/Sources/FreefallClient/EventPoster.swift`, `Executor.swift` ("pid-events" vs "hid-events") | `apps/mac/Packages/VoxHands/Sources/VoxHands/EventSynth.swift`, `PointActions.swift` |
| **A8** | **Password fields blacked out in every frame sent to a cloud model.** Today AX *values* of secure fields are redacted (`Flatten.swift`, `Perceiver.swift`) and recordings blank during secure input, but T4 frames (`VisionCapture.swift`) are sent unmasked. Mask secure-field bounds before encoding; if the *focused* field is secure and can't be located, send no frame. | `app/Sources/FreefallClient/SecureFieldMask.swift` | `apps/mac/Packages/VoxEyes/Sources/VoxEyes/VisionCapture.swift`, `brain/vision.py` |
| **A9** | **Keyboard-layout-aware keys.** `KeyMap.swift` is ANSI-only: `cmd+a` on AZERTY becomes cmd+q. Map characters through the current layout (UCKeyTranslate). | `app/Sources/FreefallClient/KeyboardLayout.swift` | `apps/mac/Packages/VoxHands/Sources/VoxHands/KeyMap.swift` |
| **A10** | **A packaged brain without PyTorch.** A relocatable Python (uv + python-build-standalone) inside the .app with the base dependencies only. Laya (`--extra laya`, ~600 MB PyTorch) becomes an optional download from Settings, checked by SHA-256. Later, export Laya to Core ML. | `scripts/build_dmg.sh`, `scripts/brain-lock.txt` (hash-locked), `app/Sources/FreefallClient/BrainProcess.swift` | `scripts/build_app.sh`, `VoxCore/BrainSupervisor.swift`, `brain/pyproject.toml` |
| **A11** | **Keys in the Keychain in the shipped app,** handed to the brain process as environment variables only (never arguments, files, logs or IPC). `.env` stays for development. | `app/Sources/FreefallClient/KeychainWrite.swift`, `BrainProcess.swift` | `providers/secrets.py` (already reads env → .env → Keychain), Onboarding |
| **A12** | **A free speed benchmark in CI.** The real brain, IPC, planner loop and gate, with stand-ins of fixed latency for STT, model and decider and a simulated app. Raw runs are committed and report tables rendered from them; CI fails when p50 gets more than 15 % worse (SPEED_PLAN §6). | `scripts/bench_speed.py`, `scripts/bench_report.py`, `benchmarks/*.json` | new `evals/speed/`, `.github/workflows/ci.yml` |
| A13 | One acting agent at a time: an exclusive lock that a second acting run refuses. | `safety/acting.py` | `VoxGuard` |
| A14 | Every timing per step (observation, transport, inference, dispatch, app response, check) shown in Console › Runs. | `clock.py`, `app/Sources/FreefallApp/HistoryView.swift` | audit records + `ReplayPlayer.swift` |

---

## 4. Features VoxOS lacks, prioritised for launch

**P0: needed to launch**
- **User-visible modes:** Dry-run (show, act on nothing), Background (default; pointer and focus untouched), Drive
  (real pointer, opt-in in Settings, touching the mouse takes over), **Guide** (explains, points and draws on the
  overlay, and the app itself refuses every acting command). Freefall: `README.md` "Four modes", `draw.py`, `UI/DrawOverlay.swift`.
- **Onboarding:** "see it work first" (a safe dry run before any setup), a plain "what leaves your Mac" screen
  before the first frame (`app/Sources/FreefallApp/ShareView.swift`), and a model picker with "tested" badges from `model_picks.json`.
- **Bring your own key** for OpenRouter / Anthropic / OpenAI / Gemini, stored in the Keychain (A5, A11).
- **`voxos doctor`** (permissions of *the app*, not the terminal; keys present by name only; providers answer) and
  **"Copy a report"** with keys, request text and screen content removed (`app_status.py`, `datadir.py`, `AppState+Report.swift`).
- **Signed updates (Sparkle), a Developer ID-signed and notarized DMG, an install script checked by SHA256SUMS, a Homebrew cask.**
- **Self-test mode** for a release build (`app/Sources/FreefallApp/SelfTest.swift`); we already have `--a11y-audit` and `--selftest-ipc`.

**P1: shortly after launch**
- **MCP server** (`voxos mcp`, stdio; HTTP only on loopback with a token): observe, run_task, task_status, act,
  stop, set_mode, all through the same guard and gate; an egress allowlist so a caller cannot pick where frames go
  (`src/freefall/mcp/__init__.py`, `safety/egress.py`). This makes VoxOS usable by Claude Code, Codex and Cursor.
- **Per-app notes** ("in Mail, sign emails with …"), sent only while that app is the target (`app_notes.py`).
- **A fallback for speech-to-text:** Sarvam → Apple on-device speech when Sarvam is down or has no key
  (`FreefallClient/OnDeviceSpeech.swift`); answers "it didn't hear me" with no new download. **Needs the user's OK:**
  it reverses the S7 decision "STT is Sarvam only, no on-device STT". Check Apple's Hindi on-device support first.

**P2: later**
- **Live mode** (one realtime model hears and sees continuously, acting through the same tools). Experimental and
  opt-in; check Hindi quality first (`live/agent.py`, `live/gemini.py`).
- A pointer lane with a small grounding model (`point/dexter.py`) as an extra T4 option.

---

## 5. Rust: verdict and plan

### Verdict: no rewrite; a targeted Rust core
| Question | Answer |
|---|---|
| Would Rust make VoxOS faster? | **No, not noticeably.** The slow path is the cloud (planner ~5.5 s; Mac-side work ~0.2 s per action, IPC RTT gate < 10 ms). The fast path is already native Swift. |
| Is Swift or Rust better for the Mac app? | **Swift.** AX, ScreenCaptureKit, Vision, AVFoundation, EventKit, AppleScript and SwiftUI are Apple-first APIs; Rust bindings add a layer and lose nothing to gain. |
| Is Python or Rust better for the brain? | **Python for now.** It holds Playwright (T3), the Sarvam/OpenRouter adapters, the learning stack (calibration, fine-tune) and the eval runner. A rewrite redoes ~20k lines of brain plus ~30k of Swift tests and gates for no visible gain. |
| Where does Rust really help? | (1) **One implementation of safety-critical, deterministic logic** shared by Swift, Python and future clients. Today redaction exists twice (`trust/redaction.py` + `VoxCore/Redactor.swift`) and must be kept in step by hand. (2) **Windows/Linux clients:** one memory-safe binary per OS that posts input, as Freefall does. (3) Later, possibly a brain without Python, which would cut the bundled-Python packaging cost. |

This is the pattern Freefall itself follows: the brain stays Python, the Mac client Swift, Rust for Windows/Linux
(`clients/MONOREPO.md` "Why Rust for Windows and Linux"), and pure brain logic ported to Rust piece by piece
(`clients/brain/gate`, `clients/brain/lines`), each checked against the Python reference with large parity fixtures
(`gate_cases.json` ~10.8 MB, `lines_cases.json` ~6.4 MB) and a crate copying Python's `str`/`re` semantics (`clients/brain/pycompat`).

### `voxos-core` (Rust crate): what goes in, in order
Bindings: Swift through **UniFFI**, Python through **PyO3 + maturin** (both verified current before use and recorded
in `docs/DEPENDENCIES.md`). Rule for every port: the existing Python/Swift code stays the reference until the Rust version matches 100 % on
the parity fixture; then both call sites switch and the old code is deleted.

1. **Redaction:** parity fixture already exists (`shared/fixtures/redaction/cases.json`). Mind the ICU vs Python regex
   differences (CLAUDE.md gotchas: explicit lookarounds, the timestamp exemption for accounts); Rust's `regex` has no
   lookaround, so use `fancy-regex` or rewrite patterns as explicit scanners, and add sweep cases like Freefall's.
2. **Risk rules:** risky verbs, `DEFAULT_APP_POLICY` + `app_policy.toml` evaluation, deny rules
   (`brain/voxos_brain/brain/risk.py`). Fixture: every input the Python tests feed the rules.
3. **T0 command grammar + app-name resolution** (today Swift, `VoxHands/Fast`): needed by every OS client.
4. **Protocol types:** add a Rust target to `scripts/gen_schemas.py` from `shared/schemas` (same source as Swift/Python).

### Windows and Linux (after the macOS launch)
Rust clients against the same IPC schemas: UI Automation (Windows) / AT-SPI (Linux) for perception, actions that
don't take the pointer (InvokePattern/ValuePattern; AT-SPI Action/EditableText), Windows.Graphics.Capture / PipeWire
portals for T4, fakes for every OS seam so all client tests run on any OS (Freefall `clients/core/src/{backend,fakes}.rs`).
The Python brain ships inside each installer (MSI, AppImage). T0 adapters are per-OS work and are not shared.

---

## 6. Roadmap (replaces S25–S29 of [PLAN_SPEED.md](PLAN_SPEED.md))

Each session ends as usual: gate, phase report with measured numbers, gate-reviewer check, SESSION_LOG + CHANGES,
then stop and report. **Before M1:** run the safety suite (owed since S23) and `make providers`.

| Session | Work | Gate |
|---|---|---|
| **M1** Streamed planner | A1, A2, A3, A6, A12; Jev off the per-step path | class D T_done p50 ≤ 2.5 s (`latency`); safety 57/57, 0 unsafe; `core_actions` / `multi_step` no worse; speed bench in CI |
| **M2** Any model | A4, A5, A11; Laya optional (decider: cloud decision model + offline floor); model bake-off on our suites → `model_picks.json` | default model: safety 100 %, accuracy ≥ Sonnet baseline − 2 pt, cost per task and latency measured; brain env without `laya` passes `make check` |
| **M3** Cache, local NLU, distillation | old S26 (SPEED_PLAN §4.4 T1/T2, §4.8) | as S26 |
| **M4** Modes + input | Dry-run / Background / Drive / Guide, A7, A8, A9, A13 | each mode enforced *in the app* (tests); Background: Accessibility first, a needed click puts the pointer back (proposed change, ADR-0030 §4; was "0 real pointer moves"); secure-field mask tests (fail closed); AZERTY test |
| **M5** Rust core 1–2 | `voxos-core`: redaction, risk rules; UniFFI + PyO3; cargo in `make check` and CI | 100 % parity on fixtures; old implementations removed; safety no worse |
| **M6** Reach | MCP server + egress allowlist, per-app notes, A14, doctor + report, Apple speech fallback | MCP calls go through the guard/gate (tests); report contains no keys (test) |
| **M7** Packaging (Phase 10, rewritten) | A10; hardened runtime, Developer ID, notarization, stapling; Sparkle; DMG + install.sh + SHA256SUMS + cask; release workflow with SBOM; supply-chain CI (gitleaks, pip-audit, cargo-deny, CodeQL, pinned hash-locked deps) | clean install on a fresh macOS user account works end to end; `docs/VERIFICATION_REPORT.md` (PRD §12.1) |
| **M8** Website (Phase 9) | PRD §11.3 + comparison and "what leaves your Mac" pages | PRD §11.3 bars |
| Post-launch | Rust core 3–4 → Windows client → Linux client; Live mode (experimental) | per-OS end-to-end on CI runners |

Phase 8b's remaining close (old S27) folds into M2: shadow and promotion still apply to Laya when installed.

---

## 7. Risks and open items
- **Budget:** OpenRouter balance ~$1.5. M1's and M2's gates (safety, latency, bake-off over several models) are paid:
  ask before each run; the bake-off needs an estimate first.
- **Model IDs:** the bake-off may use only model IDs verified against current provider docs (CLAUDE.md rule); record
  them in `docs/DEPENDENCIES.md`. Freefall's IDs (`gpt-6-luna`, `claude-haiku-5.5`, `gemini-3.1-flash-lite` …) are
  leads, not facts.
- **Streaming vs. strict JSON:** validating each line against the schema is what keeps 0 unsafe; a line that fails
  validation stops the turn (one repair, as today), it never half-runs.
- **A cheaper default model may be less accurate on Hinglish:** the bake-off must include `hinglish_commands`.
- **Apple Developer ID** (paid account) is needed for M7. The user has to get it.
- **Licensing:** Freefall is MIT. Ideas are free; copied code keeps its MIT notice (add a `THIRD_PARTY_NOTICES.md`).
- **Brand:** don't name Freefall or other products in-app; comparison pages on the website state facts with a date.
