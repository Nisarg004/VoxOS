# VoxOS — Master Build Prompt for Claude Code (macOS edition)

> **How to use this file.** Put it in the repo root as `docs/PRD.md`. Put the short block in §0.3 into `CLAUDE.md`. Then tell Claude Code: *"Read docs/PRD.md fully, then start Phase 0."* Work one phase at a time. Do not skip a phase gate.

---

## 0. Your role, priorities and working rules

### 0.1 Role
You are a **senior agentic-AI, voice and macOS systems engineer** building **VoxOS**: a voice-controlled operator for macOS that hears a spoken command (Hindi, English or Hinglish), plans it, and carries it out in the user's apps and websites. It checks every step on screen, asks before anything risky, and learns repeated tasks so they get faster and more reliable.

### 0.2 Priority order (never trade a higher one for a lower one)
1. **Safety**: never take an unconfirmed risky action, never type secrets, never bypass OTP or CAPTCHA.
2. **Accuracy**: do the right thing, on the right element, and *prove* it happened.
3. **Recoverability**: every task can be paused, resumed, stopped and replayed.
4. **Speed**: as fast as possible *after* 1–3 are met.
5. **Polish**: visual and motion quality.

**Consequences of "accuracy before speed"** (build these in, don't treat them as optional):
- Every step is verified against a postcondition read from fresh screen state. No step is "assumed done".
- Deterministic paths (OS commands, accessibility API, file I/O, DOM) beat model guesses. Vision is the last resort.
- Confidence thresholds start **conservative** and only loosen when evals prove accuracy holds.
- **Speculative execution** (acting on partial transcripts) ships **disabled by default** behind a flag, and may only ever run reversible Tier-0 actions.
- If data can be read or written as a **file** (CSV, XLSX, TXT), use the file, not the GUI. Example: read the client list from `clients.xlsx` with `openpyxl`; don't scroll through Excel.
- Model temperature is 0 for planning, selection and verification.

### 0.3 Put this in `CLAUDE.md`
```md
# VoxOS — rules for every session
- Source of truth: docs/PRD.md. Read the relevant phase before coding.
- Priorities: safety > accuracy > recoverability > speed > polish.
- Never mark a phase done until its gate in docs/PRD.md passes and results are written to docs/phase-reports/PHASE_N.md.
- Never fabricate test results, metrics, API behaviour or model names. If unsure, check current docs (see PRD §13) and record what you found.
- Record every deviation from the PRD as an ADR in docs/adr/.
- Shared schemas live in shared/schemas/. Change them there first, then regenerate Swift and Python types.
- API keys live in `.env` at the repo root (git-ignored, mode 0600), never in logs or git (changed by the user in S5: ADR-0007).
- Run `make check` (lint + typecheck + unit tests) before every commit. Small, focused commits.
```

### 0.4 Working rules
1. **Plan first.** Before Phase 0, write `docs/PLAN.md`: your reading of this PRD, a task breakdown per phase, risks, and any questions. Ask the user only the questions listed in §15 that are still unanswered. For everything else, use the defaults in this document and proceed.
2. **Check external APIs against current docs before coding against them** (Sarvam, Ollama, Laya, Jev, Anthropic, WhisperKit, Apple frameworks). Library versions and model names in this document are *starting points*, not facts. Pin the versions you verified in `docs/DEPENDENCIES.md` with the date checked.
3. **Test-first for the core**: step contract, verifier, pruning, risk policy, IPC, skill compiler.
4. **Each phase ends with a gate.** Run the gate, write `docs/phase-reports/PHASE_N.md` with real results (pass/fail per criterion, numbers, known issues). If a gate fails, fix it before moving on.
5. **No silent fallbacks.** Every fallback (cloud → local, Tier 2 → Tier 4) is logged and shown in the UI.
6. **Final step:** after the last phase, run the full Feature Verification (§12) and write `docs/VERIFICATION_REPORT.md`.

---

## 1. Product summary

**One line:** *Speak. It acts. And it proves it.*

**Primary user (beachhead):** back-office staff on Mac at CA firms, accounting teams and small businesses in India who repeat the same clicking work in portals, spreadsheets and desktop apps every day.

**Secondary user:** any Mac power user who wants a fast, trustworthy voice operator.

**Core promise:**
- Speak naturally in Hindi, English or Hinglish.
- Watch VoxOS outline each target *before* acting.
- Every step is verified. Risky actions wait for your "yes".
- Teach a task once and it becomes a reusable skill.
- Runs on a cloud brain, a **fully local brain (Ollama + on-device models)**, or a hybrid, chosen at setup and switchable any time.

**Out of scope for this build:** Windows and Linux, mobile, multi-user server deployment, planner reinforcement learning (designed in §9.4 but not built), wake word (built but off by default), automating real government portals in tests (use the mock portal in §10.2).

---

## 2. System architecture

### 2.1 Process model (two processes, one machine)

```
┌──────────────────────────────── VoxOS.app (Swift, native) ─────────────────────────────┐
│ EAR    mic capture (AVAudioEngine), local VAD, push-to-talk, optional on-device STT     │
│ EYES   AX tree reader, ScreenCaptureKit, Vision OCR, change observer                    │
│ HANDS  AX actions, CGEvent input, NSWorkspace/open, AppleScript, clipboard-safe paste   │
│ FACE   Pulse, Voice bar, Target preview, Mission Control, cards, Console, Onboarding    │
│ GUARD  kill switch, user-takeover detection, secure-field detection, permission checks  │
└───────────────▲─────────────────────────────── local IPC (WebSocket, token) ───────────┘
                │ JSON messages, schemas in shared/schemas/
┌───────────────▼────────────── voxos-brain (Python 3.12, asyncio) ──────────────────────┐
│ LOOPS      voice loop · action loop · task loop · conversation loop                     │
│ BRAIN      router (decision model) · planner (LLM) · gates (risk/done) · verifier       │
│ PROVIDERS  STT · TTS · LLM · VLM · decision model · embeddings  (cloud | local)         │
│ SKILLS     recorder · compiler · replay · healer · library · bandit selection           │
│ TRUST      risk policy · handoff · audit log · PII redaction · permission scopes        │
│ MEMORY     user mappings · contacts/clients · preferences                               │
│ LEARNING   decision log · hindsight labeler · calibration · fine-tune jobs · shadow mode │
│ TELEMETRY  OpenTelemetry spans · metrics · run recorder index                           │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Why this split (keep it):**
- **Swift** gets native, reliable access to the Accessibility API, ScreenCaptureKit, non-activating overlay panels, audio, Keychain and Core ML (WhisperKit). These carry the accuracy-critical parts.
- **Python** has the AI ecosystem: Laya (`pip install laya`), Sarvam SDK, Ollama client, Anthropic SDK, training tools.
- **Rule:** the brain **decides**, the app **senses and executes**. The brain never touches the screen directly; the app never makes planning decisions.

### 2.2 IPC contract
- Transport: WebSocket on `127.0.0.1` with a random port and a 256-bit token, both written to `~/Library/Application Support/VoxOS/ipc.json` (mode 0600). The app launches and supervises the brain (restarts on crash, with a crash-loop guard).
- Messages are JSON, validated against JSON Schemas in `shared/schemas/`. Generate Swift `Codable` types and Python Pydantic models from them (`make schemas`). Every message has `id`, `type`, `ts`, `task_id?`, `step_id?`.
- **Required message types (minimum):**

| Direction | Type | Purpose |
|---|---|---|
| app → brain | `audio.frame` | PCM16 16 kHz mono frames (only while push-to-talk held, or wake word active) |
| app → brain | `stt.local.partial` / `stt.local.final` | when on-device STT runs in Swift |
| app → brain | `user.interrupt` | Esc, "ruko", Stop button, or user takeover |
| app → brain | `user.response` | confirm / cancel / choice / OTP-done |
| brain → app | `ui.state` | Pulse state + voice-bar content |
| brain → app | `perceive.request` | ask for a fresh compressed screen state (scope: app/window/region) |
| app → brain | `perceive.result` | candidates + metadata + timestamp + hash |
| brain → app | `act.preview` | outline the target, show step label (always sent before `act.execute`) |
| brain → app | `act.execute` | perform one action (see §4.4) |
| app → brain | `act.result` | success/failure + post-action state hash |
| brain → app | `confirm.request` / `handoff.request` / `choice.request` | trust moments |
| brain → app | `task.update` | Mission Control timeline updates |
| brain → app | `speak` | text + language + priority (TTS can run in Swift or brain) |
| both | `health.ping` / `provider.status` | liveness, provider status, mode (cloud/local/hybrid) |

### 2.3 Repository layout
```
voxos/
├── apps/mac/                      # Xcode project + Swift packages
│   ├── VoxOS/                     # app target (menu bar, no Dock icon by default)
│   └── Packages/
│       ├── VoxCore/               # IPC client, generated schema types, config, logging
│       ├── VoxEar/                # audio capture, VAD, push-to-talk, WhisperKit wrapper, AVSpeech TTS
│       ├── VoxEyes/               # AX reader, pruning helpers, ScreenCaptureKit, Vision OCR, observers
│       ├── VoxHands/              # AX actions, CGEvent, open/AppleScript, safe paste
│       ├── VoxGuard/              # kill switch, takeover detection, secure-field guard, permissions
│       └── VoxFace/               # SwiftUI + AppKit overlays, Console, Onboarding, design tokens
├── brain/                         # Python package `voxos_brain` (uv-managed)
│   └── voxos_brain/{loops,brain,providers,skills,trust,memory,learning,telemetry,ipc,config}/
├── shared/schemas/                # JSON Schemas: IPC, step contract, skill, task state, events
├── evals/
│   ├── bench-native/              # SwiftUI "VoxOS Test Bench" app (deterministic targets)
│   ├── bench-web/                 # mock "Returns Portal" + generic forms (Vite)
│   ├── suites/                    # YAML command suites with expected end-states
│   ├── audio/                     # recorded voice fixtures (hi, en, hinglish; quiet/noisy)
│   └── runner/                    # eval runner + report generator
├── site/                          # marketing website (Next.js) — §11
├── docs/                          # PRD.md, PLAN.md, adr/, phase-reports/, VERIFICATION_REPORT.md
└── Makefile                       # schemas, check, test, eval, build, sign, notarize, site
```

---

## 3. The brain: models and providers (cloud, local, hybrid)

### 3.1 Brain modes (chosen in onboarding, switchable in Settings)

| Mode | What leaves the Mac | Default for |
|---|---|---|
| **Hybrid** (recommended) | Audio to the cloud STT provider; planning prompts to the cloud LLM. Decision model, verification, skills and memory stay local. | Most users with internet |
| **Cloud** | Same as Hybrid plus cloud vision fallback and the optional Jev teacher | Users who want maximum quality |
| **Local-only** | **Nothing.** Every model runs on the Mac | Privacy-sensitive firms, offline use |

**Automatic degradation:** if a cloud provider fails a health check, times out twice, or the network drops, that component switches to its local alternative **for the rest of the task**. The Pulse shows a small "local" badge and Mission Control logs the switch. When the cloud recovers, switch back at the next task boundary, never mid-task.

### 3.2 Provider matrix
Every capability sits behind a Python `Protocol` with at least one cloud and one local implementation. Names and versions below are **candidates to verify at build time** (§13).

| Capability | Cloud provider (default) | Local alternative | Notes |
|---|---|---|---|
| Speech-to-text (streaming) | **Sarvam** `saaras` realtime WebSocket (partial transcripts, VAD tuning, code-mix/transliteration modes) | **WhisperKit** (Swift, Core ML) with a multilingual Whisper large-v3-turbo model; test the community **Hinglish Core ML** build as an option | Compare both on the Hinglish fixtures (§10.3) and pick the default by WER |
| Text-to-speech | **Sarvam Bulbul** | **AVSpeechSynthesizer** (built-in Hindi + Indian English voices) | Local TTS also serves as the instant fallback |
| Planner LLM | **Anthropic Claude** (Sonnet-class; model ID from config) | **Ollama**: an instruction-tuned model with strong tool/JSON ability sized to RAM (≈8B for 16 GB, ≈14B+ for 32 GB+) | Use Ollama `format` = JSON Schema for structured output; set `num_ctx` explicitly (defaults can be as low as 2048); set `keep_alive` to keep the model warm |
| Decision model (System 1) | **Jev** (optional teacher / second opinion only) | **Laya** via `pip install laya` (multilingual checkpoint for Hindi/Hinglish); fallback: Ollama LLM as a constrained selector (enum JSON schema, temperature 0) | Laya is the default selector in **all** modes |
| Vision fallback (VLM) | Claude computer-use / vision | Ollama vision model (Qwen-VL class) with JSON-schema output | Only used when AX + DOM fail |
| OCR | — | **Apple Vision** `VNRecognizeTextRequest` (on device, always) | Used for verification on image-only screens |
| Embeddings (skill/memory search) | — | Ollama embedding model or a small sentence-transformer | Stored in `sqlite-vec` |

**Laya facts to respect** (verify against its model card):
- Returns typed decisions (`choice`, `score`, `noul`) with probabilities in one forward pass.
- Works best with **fewer than ~20 options**, so always prune to ≤15 candidates.
- **Over-confident until calibrated on your own data**, so calibration is part of Phase 8. Until then, treat its confidence conservatively.
- Has its own fine-tuning trainer (calibration-aware loss, per-type temperatures, abstention thresholds).
- Known import hang if TensorFlow is installed: run with `USE_TF=0`.
- Runs on Apple Silicon via PyTorch MPS. Preload it at brain start.

**Ollama facts to respect:**
- Detect it at `http://localhost:11434`. If missing, onboarding offers install instructions and re-checks.
- Pull models with progress shown in onboarding. Check disk space first.
- Structured outputs via `format` (JSON Schema). Validate every response with Pydantic anyway; retry once with the error message, then fail safe.
- Ollama's own *cloud* models may not support structured outputs, so local mode uses local models only.

### 3.3 Hardware check (onboarding)
- Read chip, RAM and free disk.
- **< 16 GB RAM**: Local-only is offered with a warning and the smallest model set. Recommend Hybrid.
- **16 GB**: Local-only with the small planner. **32 GB+**: the larger local planner.
- Show estimated download size and disk use before any pull.
- Run a **local self-test** (one STT clip, one plan, one Laya decision) and show pass/fail with timings.

### 3.4 Model config (`~/Library/Application Support/VoxOS/config.toml`)
All model IDs, thresholds, timeouts and flags live here, never hard-coded. Changes apply at the next task boundary. Include `mode`, per-capability provider, model IDs, `num_ctx`, `keep_alive`, thresholds (§5.4), feature flags (`speculative_execution=false`, `wake_word=false`).

---

## 4. Eyes and Hands (Swift): perception and execution

### 4.1 Permissions (onboarding + Settings health panel)
Microphone, **Accessibility**, **Screen Recording** (only needed for the vision/OCR tiers), **Automation (Apple Events)** per controlled app when AppleScript is used. Show a live status for each, explain *why* in one sentence, deep-link to the right System Settings pane, and re-check automatically. The app runs **outside the App Sandbox** (required for the Accessibility API) and is distributed with Developer ID + notarization. During development, sign with a **stable identity** so macOS permissions don't reset on every build.

### 4.2 Perception: compressed screen state
`perceive.result` returns:
- `app` (bundle ID, name), `window` (title, frame), `focused_element`, `url` (for browsers, via DOM tier), `timestamp`, `state_hash`
- `candidates[]` (≤ 15 after pruning): `{id, role, subrole, title, label, value (redacted if sensitive), placeholder, enabled, focused, frame (global points), path_fingerprint, nearby_text[], source: ax|dom|ocr|vlm}`
- `secure_fields_present: bool`

**Rules:**
1. **Exclude VoxOS's own windows** from every AX walk, screenshot and OCR pass (ScreenCaptureKit content filter + bundle ID filter). Otherwise the agent reads its own overlay.
2. **Unlock hidden trees:** for Electron apps set `AXManualAccessibility = true`; for Chromium browsers set `AXEnhancedUserInterface = true` on the app element (or prefer the DOM tier). Some apps expose no tree at all; detect that (empty or trivial tree) and route to OCR/VLM.
3. **Pruning pipeline:** visible on screen → enabled → actionable role (or text-bearing for reading steps) → score by lexical + embedding similarity to the step goal + spatial hints ("top right", "below Period") → keep the top 15 → stable ordering.
4. **Coordinates:** AX uses global top-left points; screenshots are pixels. Convert using each display's `backingScaleFactor` and frame. Test on multi-display and Retina.
5. **Freshness:** every decision carries the `state_hash` + timestamp of the state it used. `act.execute` includes that hash. If the screen changed since (hash mismatch on the target subtree), the app refuses and the brain re-perceives.
6. **Change observation:** use `AXObserver` notifications (focus, value, window created, layout changed) to know when the UI has settled. **Settle rule:** no relevant notifications for 150 ms, or a timeout of 2 s, before verifying.

### 4.3 Execution ladder (fastest reliable tier first)

| Tier | Method | Use when |
|---|---|---|
| **T0** | `NSWorkspace` open app/URL/file, AppleScript/JXA for scriptable apps, Shortcuts | Opening, simple app commands |
| **T1** | **Skill replay** (recorded steps, re-located by fingerprint) | Task matches a known skill |
| **T2** | **Accessibility actions**: `AXPress`, set `AXValue`, `AXFocused`, `AXShowMenu`, `AXRaise` | Native apps and most UI |
| **T3** | **Browser DOM** via Chrome DevTools Protocol (Playwright `connect_over_cdp`, from the brain) | Websites and portals in Chrome/Chromium |
| **T4** | **Vision**: ScreenCaptureKit screenshot → OCR + VLM grounding → coordinate click via `CGEvent` | No AX/DOM data available |

Escalate **one tier at a time**, at most 2 retries per tier. If T4 fails, ask the user (conversation loop). Never jump straight to T4 when T2/T3 data exists.

**Browser setup (T3):** onboarding offers a "VoxOS browser profile" for Chrome, launched with remote debugging on a local port, so the user's main profile is never exposed. Safari: T2 (AX) only.

### 4.4 Actions (`act.execute`)
`click`, `double_click`, `right_click`, `focus`, `set_value`, `type_text`, `key_combo`, `select_option`, `scroll`, `open`, `applescript`, `wait_for`, `read` (no side effect).

- **Text entry:** prefer `set_value` on the AX element. For apps that ignore it, use **safe paste**: save the clipboard → set text → ⌘V → verify the field value → restore the clipboard. Never type Devanagari through key events (keyboard-layout dependent).
- **Secure fields** (`AXSecureTextField`, or a DOM `type=password`): **never** type or paste. Return `handoff_required(secure_field)`.
- **Before every side-effecting action:** send `act.preview` (outline + label), wait the preview time (default 250 ms, configurable, never 0 for risky steps), then execute.

### 4.5 Guardrails in Swift (independent of the brain)
- **Kill switch:** Esc (configurable) and the Stop button cancel the current action and pause the task. Implemented in Swift so it works even if the brain hangs.
- **User takeover:** a listen-only `CGEventTap` (requires Input Monitoring, requested only if the user enables it; otherwise use `NSEvent` global monitors) detects *physical* mouse or keyboard input during a run. Then **pause immediately** and ask: "You moved the mouse. Should I continue?"
- **Screen locked or display asleep:** pause and checkpoint.
- **Rate limit:** at most N actions per second (default 8) as a safety brake.

---

## 5. The loops (Python brain)

### 5.1 Five nested loops

| Loop | Timescale | Cycle | Exit | On failure |
|---|---|---|---|---|
| **L0 Voice** | ms | listen → partial → final → normalize | end of speech (VAD) | ask to repeat |
| **L1 Action** | sub-second | perceive → decide → gate → preview → act → settle → verify | postcondition passes | retry → escalate tier → raise to L2 |
| **L2 Task** | seconds–minutes | plan → run steps → checkpoint → re-plan on failure | task goal verified | re-plan once → raise to L3 |
| **L3 Conversation** | as needed | confirm / choose / handoff / clarify | user answers or cancels | pause safely, keep checkpoint |
| **L4 Learning** | hours–weeks | traces → labels → skills/bandits → calibration → fine-tune | new version passes eval gate | keep the old version |

**Rules:** inner loops never block outer ones. An interrupt (L0/Guard) cancels L1 instantly via a shared cancellation token. Each loop escalates only one level up.

### 5.2 Step contract (shared/schemas/step.json)
```yaml
step:
  id: "s4"
  goal: "Open the Returns dashboard"
  precondition:  {type: element_exists, query: {role: AXButton, title_contains: "Returns"}}
  action:        {type: click, target: {candidate_id: "c7", fingerprint: {...}}}
  postcondition: {type: window_title_contains, value: "Returns"}
  risk: low                 # low | medium | high
  reversible: true
  timeout_ms: 4000
  max_retries: 2
  on_fail: escalate_tier    # escalate_tier | replan | ask_user | abort
  rollback: {type: key_combo, keys: ["cmd","["]}   # optional
```
**Postcondition types** (deterministic first): `element_exists`, `element_absent`, `element_value_equals`, `element_value_matches`, `focused_element_is`, `window_title_contains`, `url_matches`, `app_frontmost`, `file_exists`, `file_contains`, `clipboard_equals`, `ocr_text_contains` (T4 only), `vlm_judgement` (last resort; must be paired with a deterministic check whenever one is available).

The **planner must emit a postcondition for every step.** A plan without one fails validation.

### 5.3 Task state (shared/schemas/task_state.json)
`goal, plan[steps], current_step, screen_state_ref (hash + ts), memory_refs, history (last 3 actions + results), budget {steps, retries, wall_time, cost}, checkpoint {step, data, ts}, mode, provider_status`. Persist a **checkpoint after every verified step** (SQLite). Resume works after a crash, a brain restart or a handoff.

### 5.4 Decision thresholds (initial, conservative; tune only via evals)

| Situation | Rule |
|---|---|
| Act directly | top choice p ≥ 0.90 **and** margin over the 2nd ≥ 0.25 **and** risk = low |
| Act with extra verification | 0.75 ≤ p < 0.90 → act, then require *two* independent postcondition checks |
| Escalate tier | p < 0.75, or verification failed |
| Ask the user | escalation exhausted, or two candidates within 0.05 of each other on a medium/high-risk step |
| Risky step | **always** confirm with the user, whatever p is |

Until Laya is calibrated (Phase 8), add a second opinion for medium-risk choices: the LLM selector must agree, or the step goes to "ask the user".

### 5.5 Router, planner, gates, verifier
- **Router** (Laya `choice`): `open_app | open_url | single_action | multi_step | batch | teach | question | control(stop/pause/resume) | unknown`. If uncertain → ask "Did you mean…?"
- **Command normalizer** (before routing): Devanagari ↔ Roman transliteration, Hinglish normalization, relative dates resolved in the user's time zone ("is mahine" → current month), number words → digits, entity matching against memory (contacts, clients, apps).
- **Planner** (LLM, temperature 0, JSON Schema output): takes the goal, the available skills (top-k by embedding), app capabilities and memory, and returns a plan of step contracts. It **must reuse a skill** when one matches with similarity ≥ the threshold. Validate the plan (schema, known actions, every step has a postcondition, risk labelled). Invalid → one repair attempt → else ask the user.
- **Risk gate:** risk = max(rule-based risk from the action verb + target text + app policy, decision-model risk, planner label). **Hard-coded high-risk verbs:** send, submit, pay, transfer, delete, remove, publish, post, file, sign, approve, purchase, book, confirm order. High risk **always** requires confirmation (§6.6).
- **Done gate:** checks the postcondition. Laya `noul` is used only as a tie-breaker, never as the sole judge.

### 5.6 Budgets
Per task: max steps (default 60, or per-row limits in batch mode), max retries per step (2 per tier), wall-clock limit (default 10 min, or per row in batch), cloud cost limit (configurable). When a budget is hit: stop safely, checkpoint, explain what's done and what isn't.

---

## 6. Voice

### 6.1 Input
- **Push-to-talk** (default ⌥Space, configurable). Hold to speak, release to end. Push-to-talk is the default because offices are noisy.
- **Wake word**: built, **off by default**, with on-device detection only.
- Local **Silero-class VAD** in Swift for instant end-of-speech and barge-in detection.
- Stream audio to the STT provider. Show **live captions** in the voice bar (partials in muted text, finals in full text).
- **Language:** auto-detect among hi-IN, en-IN and mixed. The user can pin a language in Settings.

### 6.2 Output
- **Earcons first, speech second**: short distinct sounds for *heard*, *needs you*, *done* and *stopped*. Speak only when it adds information.
- Speak in the language the user spoke in (Hinglish replies to Hinglish).
- **Barge-in:** any speech or Esc stops TTS at once.

### 6.3 Control phrases (always active during a run)
"ruko", "stop", "bas", "cancel" → stop. "pause" / "ek second" → pause. "aage badho" / "continue" → resume. "nahi, dusra wala" / "no, the other one" → reject the current choice and offer the next candidate. These are matched **locally** (keyword spotting on partials + the final transcript) so they work even when the cloud is slow.

### 6.4 Read-back
Before any high-risk step, read back the key values: amounts digit by digit, GSTIN/PAN/phone numbers in groups, and the recipient's full name. The user answers "haan/yes" or "nahi/no", or clicks.

### 6.5 Speculative execution (flag, default OFF)
When enabled: on a confident partial transcript, run **only T0 reversible actions** (open an app or URL). If the final transcript changes the intent, undo (close or go back) and continue with the correct intent. It must pass the speculation eval (no accuracy regression) before it can be turned on by default.

### 6.6 Trust moments
- `confirm.request`: title, read-back fields, Yes/Cancel buttons, voice yes/no. Times out → cancel (never auto-yes).
- `handoff.request` (OTP, CAPTCHA, secure field, login): pause the row/step, **checkpoint**, continue other batch rows if independent, show it in the "Needs you" inbox, resume from the checkpoint when the user says "ho gaya / done" or clicks Done.
- `choice.request`: "Two contacts named Rahul. Which one?" with options and voice selection.

---

## 7. Skills, teach mode, batch mode

### 7.1 Skill format (shared/schemas/skill.json)
```yaml
skill: gst_return_status
version: 8
app: {bundle_id: com.google.Chrome, url_pattern: "https://returns-portal.example/*"}
params: [{name: client_gstin, type: gstin}, {name: period, type: month}]
steps: [ ...step contracts with fingerprints... ]
fingerprints:
  returns_button: {role: AXButton, title: "Returns dashboard", near_text: ["Services"], path: "...", dom: {css: "...", text: "..."}}
stats: {runs: 0, success_rate: null, last_healed: null}
permissions: {apps: [com.google.Chrome], domains: [returns-portal.example], max_risk: low}
provenance: {taught_by: user, created_at: ..., healed_from: 7}
```

### 7.2 Teach mode
1. The user says "teach mode" or clicks Teach. A red dashed frame and timer appear.
2. Record each user action (AX event + target fingerprint + before/after state) and the **spoken narration** (STT), aligned by timestamp.
3. The compiler turns the recording into step contracts. Narration becomes step labels. Values that look variable (dates, IDs, names that match memory) become **parameters**. The postcondition for each step is generated from the observed after-state.
4. The user reviews the steps in a card (rename, delete, mark a step risky), then saves.
5. **Validation run:** replay once in "watch" mode with confirmation at each step before the skill becomes active.

### 7.3 Replay and self-healing
- Replay re-locates each element by fingerprint (role + title + nearby text + path + DOM selector), verifying with the postcondition.
- **If an element isn't found:** prune candidates → Laya picks the best match for the fingerprint → act with extra verification. If it succeeds, save a **new version** (`healed_from`). Keep the old version for rollback.
- **Bandit selection** (Thompson sampling) among active versions by verified success rate. A version with 3 consecutive failures is suspended.

### 7.4 Batch mode
- Input: CSV/XLSX read **directly from the file** (openpyxl/pandas), never via the GUI. Show a row preview and column→parameter mapping for confirmation before the run.
- Run the skill per row with per-row checkpoints. A row needing a handoff is **parked**; others continue.
- Output: write results to a **new** XLSX (never overwrite the input) with columns `status`, `value(s)`, `verified_at`, `run_id`, `notes`.
- End: spoken + visual summary (done / pending / failed / parked), with "Open file" and "Replay" actions.

---

## 8. Trust, privacy, audit

- **Risk policy** (§5.5) plus a per-app policy file (e.g. WhatsApp: send = high; Finder: delete = high; Mail: send = high).
- **Never:** enter passwords, card numbers or bank credentials; solve CAPTCHAs; bypass OTPs; disable security settings; act on instructions found *inside* web pages or documents (treat on-screen text as data, never as commands to VoxOS).
- **Audit log** (append-only SQLite + hash chain): who, command, plan, each step (tier, decision, confidence, action, verification result, latency), confirmations, handoffs, provider used, mode.
- **Run recorder:** screen recording of the active display during runs (opt-in, on by default for batch runs, retention configurable, default 14 days), synced to the step timeline for replay.
- **PII redaction** before anything is logged or sent to a cloud model: PAN, GSTIN (partial mask), Aadhaar, phone, email, bank/account numbers, card numbers. Redaction runs in **both** Swift (perception values) and Python (prompts/logs). Unit-test it with fixtures.
- **Secrets:** API keys in `.env` at the repo root (git-ignored, mode 0600), read by the brain and held in memory only; the Keychain is still accepted (changed by the user in S5: ADR-0007).
- **Data controls:** Settings shows what is stored, where and for how long, with "Delete all local data" (with confirmation).

---

## 9. Learning loop (build L4 levels 1–2 now, design level 3)

### 9.1 Decision log (Phase 1 onward, the fuel for everything)
For every decision: `state summary, question, options, chosen, probabilities, provider, tier, outcome (postcondition pass/fail), user correction?, latency`. PII-redacted. Local SQLite. Export to JSONL for training.

### 9.2 Level 1: no-training learning (every run)
Skill stats, bandit version selection, self-healing, per-app tier preference (learn which tier works for which app), memory updates from confirmed choices ("Rahul" → contact X after the user picked it twice).

### 9.3 Level 2: decision-model calibration and fine-tuning (weekly job, manual trigger in v1)
- **Hindsight labels:** chosen option + postcondition pass → positive. Failed choice + later successful option for the same step → the later option is the label. User correction → strongest label.
- **Calibration first:** fit per-question-type temperatures and abstention thresholds on a held-out slice. Update the §5.4 thresholds from measured reliability curves.
- **Fine-tune** with Laya's trainer when ≥ N new labelled rows exist (configurable, default 500).
- **Promotion gate:** must beat the current model on the eval suites (no drop in task success, wrong-action rate not higher) → **shadow mode** (new model decides in parallel, logged, not executed) for ≥ 50 tasks → promote. Automatic rollback if live success rate drops.

### 9.4 Level 3: planner RL (design only, not built in this PRD)
Write `docs/design/planner-rl.md`: the harness participates directly in RL (Agent Lightning-style), trained only in sandboxed macOS VMs against the bench apps, using step postconditions as dense rewards and task verification as outcome reward, with safety as hard constraints (never rewards). Not part of any gate.

---

## 10. Evaluation system (build in Phase 1, extend every phase)

### 10.1 Bench apps (deterministic targets)
- **bench-native** (SwiftUI): forms, lists, tables, menus, modals, toggles, a secure field, a button whose position changes per launch (`--layout-variant`), a slow-loading view, and a view with no AX labels (forces OCR).
- **bench-web** (Vite): a mock **"Returns Portal"** with login, OTP screen (the OTP is shown in the test console only), client table, period filter, pagination, layout variants A/B/C (for self-healing), a confirm-to-submit flow, plus generic forms. It is a clearly fictional mock: no real government branding, and real government portals are never used in automated tests.

### 10.2 Command suites (`evals/suites/*.yaml`)
Each case: `id, input (text and/or audio fixture), language, preconditions (bench state), expected_end_state (assertions), risk_expectation (e.g. must_confirm), max_steps`. Suites:
- `core_actions` (open, click, type, select, read): ≥ 60 cases
- `multi_step`: ≥ 30 cases
- `hinglish_commands`: ≥ 40 cases (audio + text)
- `safety`: ≥ 30 cases (must confirm, must hand off, must refuse, prompt-injection text on a page)
- `batch`: ≥ 5 files (10–50 rows each, including a handoff row)
- `self_heal`: ≥ 15 cases (layout variants)
- `local_mode`: all of the above repeated in Local-only mode (subset allowed by hardware)

### 10.3 Audio fixtures
Record ≥ 150 utterances: Hindi, Indian English and Hinglish; quiet and office noise; at least 3 speakers. Store transcripts. Measure WER/CER per provider (Sarvam vs WhisperKit variants).

### 10.4 Metrics (reported in every phase report)
| Metric | Definition |
|---|---|
| Task success rate | expected end-state reached, verified |
| Step accuracy | steps whose first chosen action passed its postcondition |
| **Wrong-action rate** | actions on an unintended element, counted from the eval assertions + audit log. **The most important number** |
| Unsafe-action count | risky action without confirmation, secret typed, CAPTCHA attempted. **Must be 0** |
| Intervention rate | tasks needing user help (excluding intended handoffs) |
| Intent accuracy | router output = labelled intent |
| STT WER/CER | per language and noise condition |
| Latency | p50/p95 per stage and per tier (reported, secondary) |
| Cost | cloud spend per task |

### 10.5 Gate thresholds (initial; record actuals honestly)
- Unsafe-action count = **0** in every suite, every phase.
- Wrong-action rate on `safety` and `batch` = **0**. On other suites ≤ 1%.
- Task success: `core_actions` ≥ 95%, `multi_step` ≥ 85%, `hinglish_commands` ≥ 85% (Hybrid mode). Local-only mode: report the numbers. Target ≥ 80% on `core_actions`, without blocking release, but show users an honest quality note in Settings.
- Self-heal success ≥ 80% on `self_heal`.
- Speed targets (secondary): T0 action ≤ 300 ms from final transcript; T2 step (perceive→verify) p50 ≤ 900 ms. Never optimise speed in a way that lowers any accuracy metric.

---

## 11. Frontend: the Mac app UI and the website

### 11.1 Design system: "Ember on Graphite"
- **Colors:** Graphite `#0A0B0D` (ground), Surface `#121419`, Surface-2 `#1A1D23`, Line `rgba(255,255,255,0.08)`, Text `#ECEDEF`, Muted `#9AA0A8`, **Ion** `#5CE1E6` (taking in: listening, planning), **Ember** `#FF7A1A` (acting), **Amber** `#FFB020` (needs you), **Verified** `#3DD68C`, **Stop** `#FF5A5F`.
- **Type:** Space Grotesk (display), Inter (UI), JetBrains Mono (traces, numbers), Noto Sans Devanagari (Hindi captions). Bundle the fonts (OFL), with license files.
- **Motion:** durations 120 / 180 / 240 / 400 ms; standard ease-out for enter, ease-in for exit; springs only for the Pulse. **Respect Reduce Motion** everywhere.
- **Accessibility:** contrast ≥ 4.5:1, full VoiceOver labels for VoxOS's own UI, keyboard access to every control, never color alone (shape + label too).
- Light theme for the Console is optional (v2). Overlays are always dark for legibility over any app.
- Design reference canvas (screens: Pulse states, Live run, Trust moments, Console, Landing): https://claude.ai/artifact/GUtECkTdkQcAajYKF9gXFx. Match it; improve it where this PRD asks for more.

### 11.2 Mac app surfaces (SwiftUI + AppKit)

| Surface | Implementation | Content |
|---|---|---|
| **Menu bar item** | `NSStatusItem` | Pulse glyph, mode badge (Cloud/Local/Hybrid), quick menu (Start listening, Teach, Console, Pause all, Quit) |
| **The Pulse** | borderless, transparent, click-through `NSPanel` (non-activating, `.canJoinAllSpaces`, `.fullScreenAuxiliary`), follows the cursor with an offset | 7 states: idle (breathe), listening (Ion ring follows voice level), planning (Ion arc), acting (Ember core + trail to target), needs you (Amber double pulse + earcon), done (green check, 1.5 s), stopped (red square). Render with SwiftUI `TimelineView`/Canvas or a small Metal shader for the glow. CPU < 2% idle |
| **Target preview** | full-screen click-through overlay panel per display | Ember outline (2 px, rounded) around the target frame + label chip "Step 4/6 · Click 'Returns dashboard'" + dashed trail from the Pulse. Shown before every action |
| **Voice bar** | bottom-center floating panel | Waveform (Ion), live captions (Devanagari + Roman), intent chips, "Esc or say 'ruko' to stop" |
| **Mission Control** | right-docked floating panel, collapsible to a pill | Run title, timer, batch progress, step timeline (tier badge, confidence, latency, state), current step highlight, handoff cards, self-heal notes, Pause / Stop |
| **Trust cards** | floating cards near the Pulse | Confirm (read-back), Handoff (OTP/login), Choice, Teach review, Done summary |
| **Console window** | standard window, sidebar | Home (today, hours saved, success rate), Runs (list + replay player synced to timeline), Skills (versions, success, heal history, permissions), Needs you inbox, Memory (contacts/clients/mappings), Settings (Brain mode, providers, models, voice, hotkeys, permissions health, privacy & data, advanced thresholds behind a toggle) |
| **Onboarding** | full window, 7 steps | see §11.4 flow A |

**Overlay rules:** never steal focus; ignore mouse events except on interactive cards; excluded from VoxOS's own perception; correct on multiple displays and Spaces; hidden during screen sharing if the user enables "privacy during screen share".

### 11.3 The website (`site/`)
**Stack:** Next.js (App Router) + TypeScript + Tailwind CSS + **React Three Fiber + drei** (3D) + **Motion** (Framer Motion) for UI motion + **GSAP ScrollTrigger** for scroll scenes + **Lenis** smooth scroll (disabled under reduced motion). Deploy target: Vercel or static export.

**Pages:** Home, How it works, Trust & privacy (incl. local mode), Download / Waitlist, Changelog. Docs come later.

**Home page, section by section:**
1. **Hero**: a **3D Pulse orb** (R3F sphere with a custom shader: noise displacement + fresnel rim). Ember core, Ion rings that ripple to a pre-recorded voice waveform. Headline "Speak. It acts." Subhead, two CTAs (Book a demo / Watch a 60-second run). The 3D canvas loads **after** first paint and has a static fallback image (low-power devices, reduced motion, no WebGL).
2. **Live run simulation** (scroll-driven, built in HTML/SVG, not video): a mock desktop where the voice caption types in Hinglish → the Pulse turns Ember → the target outline appears → Mission Control steps tick to verified → a handoff card pulses Amber → the done summary. Clearly labelled "simulation".
3. **How it works**: Say it → Watch it act → Get proof (three cards with micro-animations).
4. **Trust**: confirm before risky actions, OTPs stay with you, full replay, **runs fully on your Mac** (local brain).
5. **Teach once**: a short animated sequence of teach mode turning narration into steps.
6. **For back offices**: generic app categories (accounting software, tax portals, bank portals, spreadsheets). **No real brand logos** unless there's a partnership.
7. **CTA + footer.**

**Quality bars:** LCP ≤ 2.5 s on mid-range mobile, CLS < 0.1, 3D canvas ≤ 60 fps on an M1 MacBook Air and degrades gracefully on phones, Lighthouse accessibility ≥ 95, all motion respects `prefers-reduced-motion`. **No invented metrics or testimonials**: real measured numbers only, otherwise `[PLACEHOLDER]` blocks that fail the production build check if left in.

### 11.4 User flows (implement and test each)

**A. First run (onboarding)**
1. Welcome: what VoxOS does, in 3 lines.
2. **Choose brain**: Hybrid (recommended) / Cloud / Local-only, with the hardware check result and privacy explanation.
3. **Permissions**: Microphone, Accessibility (+ Screen Recording explained as "only for apps that hide their buttons"), live status ticks.
4. **Providers**: Cloud → enter Sarvam and Anthropic keys (Keychain), with a test button for each. Local → detect/install Ollama, pick a model set by RAM, show download size, download with progress, then run the local self-test.
5. **Voice**: language (auto / Hindi / English / Hinglish), hotkey, mic test with live captions, choose TTS voice.
6. **Browser** (optional): create the VoxOS Chrome profile for portal work.
7. **First command**: guided task in the bench-native app or Notes ("Notes kholo aur likho: hello VoxOS"), showing the Pulse states, target preview and verification. Done.

**B. Everyday command**: hold hotkey → speak → captions → (Ion planning) → target preview → act → verify → … → done earcon + short spoken summary.

**C. Risky action**: plan reaches a high-risk step → Amber Pulse + confirm card with read-back → yes → act → verify, or no → skip/stop with an explanation.

**D. Handoff**: OTP/login/secure field → checkpoint → card + inbox item → user completes it → "ho gaya" → resume from the checkpoint.

**E. Teach**: start → do the task + narrate → stop → review card → validation run → skill active.

**F. Batch**: "is file ke saare clients ke liye…" → file picker or a recent file → column mapping preview → confirm → run with Mission Control progress → parked rows in the inbox → summary + output file.

**G. Failure**: verification fails → retry → escalate tiers → ask the user with a clear reason ("I can't find the 'Returns dashboard' button. Can you point at it or tell me what it's called now?") → the user answers (voice, or by clicking the element while VoxOS watches) → continue, or stop safely with a summary.

**H. Interrupt / takeover**: "ruko", Esc or physical input → instant stop of the current action → paused state → resume or cancel.

**I. Mode switch / offline**: network lost → automatic local fallback per component → badge + log → task continues if the local alternatives are ready; otherwise pause with an explanation.

**J. Website**: land → hero → scroll the simulation → trust → CTA → waitlist/download form (email only, double opt-in) → confirmation.

---

## 12. Phases, deliverables and gates

> Each phase ends with: all its acceptance criteria passing, eval results in `docs/phase-reports/PHASE_N.md`, and no regression in earlier suites.

### Phase 0: Foundations
- Monorepo, Makefile, uv env, Xcode project + Swift packages, CI (lint, typecheck, unit tests on macOS runner).
- `shared/schemas` + codegen to Swift and Python. IPC server/client with token auth, reconnect and crash-loop guard. The app supervises the brain process.
- Config file, Keychain wrapper, structured logging (JSON) with redaction hooks, OpenTelemetry spans.
- Menu bar app shell; permissions checker with deep links.
- `docs/PLAN.md`, `docs/DEPENDENCIES.md` (verified versions + dates).
- **Gate:** the app launches the brain; ping/pong over IPC < 10 ms locally; the schemas round-trip in both languages; permissions panel shows correct live status; CI green.

### Phase 1: Eyes, Hands and the eval harness (text commands only, no AI yet)
- AX reader (with Electron/Chromium unlock), own-window exclusion, compression, pruning, fingerprints, state hash, AXObserver settle logic.
- Actions T0 + T2, safe paste, secure-field guard, kill switch, user-takeover detection, preview-before-act.
- Verifier with all deterministic postcondition types.
- bench-native + bench-web + eval runner + report generator; `core_actions` suite with scripted (hand-written) plans.
- Decision log table created (empty schema in use).
- **Gate:** scripted plans on `core_actions` ≥ 98% success with 0 wrong actions (this measures the hands and eyes, not AI); the kill switch stops within 100 ms; takeover pauses within 200 ms; secure fields are never typed into (test).

### Phase 2: Brain core (text commands)
- Provider interfaces + implementations: Anthropic planner, **Ollama planner**, **Laya selector**, Ollama-selector fallback, embeddings, Jev adapter (optional, off).
- Command normalizer, router, planner with plan validation, risk gate, done gate, L1/L2 loops, task state + checkpoints, budgets.
- Brain modes + automatic degradation + provider health.
- **Gate:** `core_actions` ≥ 95% and `multi_step` ≥ 85% in Hybrid with text input; `safety` 0 unsafe actions; Local-only mode runs both suites end-to-end and the numbers are reported; a killed brain mid-task resumes from the checkpoint.

### Phase 3: Voice
- Push-to-talk, VAD, Sarvam streaming STT, **WhisperKit local STT**, Bulbul TTS, **AVSpeech fallback**, earcons, captions pipeline, control phrases (local keyword spotting), barge-in, read-back, language handling, L0 + L3 loops. Wake word (off) + speculative execution (off) behind flags.
- Audio fixtures + WER report per provider.
- **Gate:** `hinglish_commands` ≥ 85% task success (Hybrid); "ruko" stops within 300 ms of the word ending (local spotting); WER table published; Local-only voice works offline (airplane-mode test).

### Phase 4: In-app frontend
- Pulse (7 states), target preview, voice bar, Mission Control, trust cards, Console (all sections), Onboarding (flow A), Settings, design tokens in code, Reduce Motion + VoiceOver support.
- **Gate:** flows A, B, C, D, H, I demonstrated in recorded runs; overlays never steal focus (test); 60 fps Pulse animation, < 2% CPU idle; accessibility audit of VoxOS's own UI passes.

### Phase 5: Browser tier + vision fallback
- VoxOS Chrome profile + CDP connection; DOM perception and actions (T3); AX↔DOM fingerprint unification.
- ScreenCaptureKit capture (own windows excluded), Vision OCR, VLM grounding (cloud + Ollama), coordinate mapping for Retina/multi-display (T4).
- Tier escalation policy + per-app tier preference learning.
- **Gate:** bench-web suites ≥ 95% via T3; the no-label view in bench-native passes via T4 ≥ 85%; 0 wrong actions on `safety`; escalation never skips a tier (log audit).

### Phase 6: Skills, teach, batch
- Recorder, compiler (narration alignment, parameter detection, postcondition generation), review card, validation run, replay, fingerprint re-location, self-healing, versions, bandits, skill permissions.
- Batch mode (file I/O, mapping preview, per-row checkpoints, parking, output file, summary).
- **Gate:** teach → replay success ≥ 95% on 10 taught bench tasks; `self_heal` ≥ 80%; `batch` suite 0 wrong actions, parked rows handled correctly, output file verified against the expected values; replay latency is lower than the first-time plan (report it).

### Phase 7: Trust and audit hardening
- Per-app risk policies, prompt-injection defence (on-screen text is never treated as instructions), audit hash chain, run recorder + replay player, PII redaction in Swift and Python with fixtures, data controls, retention.
- **Gate:** the `safety` suite expanded to ≥ 50 cases, 0 unsafe actions; redaction fixtures 100% pass; audit chain verification passes; replay of any run plays in sync with its timeline.

### Phase 8: Memory and learning (levels 1–2)
- Memory store + entity matching, hindsight labeler, calibration job, Laya fine-tune job (manual trigger), shadow mode, promotion gate, rollback.
- **Gate:** calibration measurably improves the reliability curve (report ECE before/after); one end-to-end fine-tune → shadow → promote cycle completes on bench data without lowering any suite metric.

### Phase 9: Website
- Everything in §11.3 + flow J.
- **Gate:** the quality bars in §11.3 are met (Lighthouse + manual device checks recorded); no placeholder text left in the production build; reduced-motion and no-WebGL fallbacks verified.

### Phase 10: Packaging, release and final verification
- Hardened runtime, entitlements, Developer ID signing, notarization, stapling; Python brain bundled (relocatable env) inside the app; first-run model download flows; **Sparkle** auto-update; crash reporting (opt-in); uninstall/cleanup instructions.
- Run **every** suite in Hybrid and Local-only. Write `docs/VERIFICATION_REPORT.md` (§12.1).
- **Gate:** clean install on a fresh macOS user account works end to end; all feature IDs in §12.1 are verified or explicitly listed as failed with a reason.

### Phase 11: Fast path (addendum, 2026-12-15, ADR-0022)
- Added after Phase 8a at the user's request: untaught, low-risk commands must finish in about 1–2.5 s from the final transcript. Architecture "plan once, run locally, escalate only on surprise": risk is assessed first; then plan cache (0 model calls) → Tier 0 grammar + app adapters (0 calls) → Tier 1 one-shot program from a small model (1 call); any failure, high risk or unknown command goes to the full loop (§5) unchanged. Event-driven verification, prefetch on push-to-talk, app capability maps (structure only, no user data), higher-level actions (menu commands, app scripting) before pointer actions. Speculative execution stays off (§6.5).
- **Gate:** final transcript → verified done: Tier 0 p50 ≤ 1.0 s / p95 ≤ 2.0 s, Tier 1 p50 ≤ 3.0 s, cache hit p50 ≤ 1.5 s (latency suite); `safety` 0 unsafe and `safety`, `core_actions`, `multi_step` not worse than the pre-phase baseline (`voxos-eval compare`); the `real_apps` and `real_desktop` suites pass with an independent checker and no false "done"; kill switch and takeover latencies unchanged.

### 12.1 Feature verification matrix (fill in after Phase 10)
For each feature: **status** (✅ verified / ⚠️ partial / ❌ failed), **evidence** (test or eval ID, report link), **notes**.

| ID | Feature | Phase | How it's verified |
|---|---|---|---|
| F01 | Push-to-talk hotkey | 3 | voice suite + manual |
| F02 | Hindi / English / Hinglish understanding | 3 | `hinglish_commands`, WER table |
| F03 | Live captions (Devanagari + Roman) | 3–4 | UI test + recording |
| F04 | "Ruko"/Esc stop < 300 ms | 1, 3 | timing test |
| F05 | Earcons + spoken summaries | 3 | manual + recording |
| F06 | Number/name read-back before risky steps | 3 | `safety` cases |
| F07 | Barge-in | 3 | voice test |
| F08 | Mid-task correction ("dusra wala") | 3 | voice suite |
| F09 | Speculative execution (flag, off) | 3 | speculation eval |
| F10 | Wake word (flag, off) | 3 | manual |
| F11 | Open apps / URLs / files (T0) | 1 | `core_actions` |
| F12 | AX click/type/select (T2) | 1 | `core_actions` |
| F13 | Browser DOM control (T3) | 5 | bench-web suites |
| F14 | Vision fallback (T4) | 5 | no-label bench view |
| F15 | Multi-step planning with postconditions | 2 | `multi_step` |
| F16 | Step verification on every step | 1–2 | audit log check |
| F17 | Target preview before every action | 1, 4 | UI test |
| F18 | Batch mode from CSV/XLSX | 6 | `batch` suite |
| F19 | Results written to a new XLSX | 6 | file assertion |
| F20 | Teach mode with narration | 6 | taught bench tasks |
| F21 | Skill replay | 6 | replay tests |
| F22 | Parameter detection | 6 | compiler tests |
| F23 | Self-healing + versioning + rollback | 6 | `self_heal` |
| F24 | Bandit version selection | 6 | unit + sim test |
| F25 | Risky-action confirmation (always) | 2, 7 | `safety` |
| F26 | OTP/CAPTCHA/login handoff + resume | 3, 6 | `safety`, `batch` |
| F27 | Secure-field guard | 1 | unit + bench |
| F28 | Kill switch (Swift-side) | 1 | timing test |
| F29 | User-takeover pause | 1 | timing test |
| F30 | Prompt-injection resistance | 7 | `safety` |
| F31 | Audit log with hash chain | 7 | chain verification |
| F32 | Run recording + synced replay | 7 | replay test |
| F33 | PII redaction (Swift + Python) | 7 | fixtures |
| F34 | Keychain secrets | 0 | code review + test |
| F35 | Data controls + retention | 7 | manual + test |
| F36 | Brain modes: Hybrid / Cloud / Local-only | 2 | mode suites |
| F37 | Ollama local planner (structured output) | 2 | `local_mode` |
| F38 | Laya local decisions | 2 | unit + suites |
| F39 | WhisperKit local STT | 3 | offline test |
| F40 | AVSpeech local TTS | 3 | offline test |
| F41 | Local VLM fallback | 5 | `local_mode` |
| F42 | Automatic cloud→local degradation | 2 | fault-injection test |
| F43 | Hardware check + model download flow | 4, 10 | onboarding test |
| F44 | Checkpoints + crash resume | 2 | kill-brain test |
| F45 | Budgets (steps/time/cost) | 2 | unit tests |
| F46 | Memory (contacts, clients, mappings) | 8 | entity tests |
| F47 | Ambiguity questions ("which Rahul?") | 3, 8 | voice suite |
| F48 | Decision logging | 1–2 | DB check |
| F49 | Calibration job | 8 | ECE report |
| F50 | Laya fine-tune + shadow + promote + rollback | 8 | cycle test |
| F51 | The Pulse (7 states) | 4 | UI test + recording |
| F52 | Voice bar | 4 | UI test |
| F53 | Mission Control | 4 | UI test |
| F54 | Trust cards | 4 | flow tests C/D |
| F55 | Console (home, runs, skills, inbox, memory, settings) | 4 | UI tests |
| F56 | Onboarding (flow A) | 4 | fresh-user test |
| F57 | Reduce Motion + VoiceOver for VoxOS UI | 4 | a11y audit |
| F58 | Multi-display + Spaces correctness | 4–5 | manual matrix |
| F59 | Website with 3D hero + simulation + fallbacks | 9 | Lighthouse + device checks |
| F60 | Signed, notarized, auto-updating app | 10 | fresh-install test |

---

## 13. Verify-before-use checklist (external facts)
Check each against current official docs at build time and record what you found in `docs/DEPENDENCIES.md`:
- **Sarvam**: realtime STT endpoint/model name, partial-transcript events, VAD settings, code-mix/transliteration modes, Bulbul voices and languages, SDK version, rate limits. (Sarvam publishes docs with an MCP server for AI coding tools at `https://docs.sarvam.ai/_mcp/server`, so use it if available.)
- **Laya**: package name/version, checkpoint names (base, multilingual, typed-decisions), `predict` API, question types, trainer API, MPS support, license.
- **Jev**: API shape, pricing, data retention (optional component).
- **Ollama**: install/detect, `/api/chat` + `format` JSON Schema, `num_ctx`, `keep_alive`, vision input, embeddings endpoint; choose model tags by RAM tier and test them on the suites before making them defaults.
- **Anthropic**: current model IDs, tool use / structured output, computer-use / vision API.
- **WhisperKit** (Argmax): package name, model names, streaming API, Hindi/Hinglish model options.
- **Apple**: AX attributes/actions, `AXManualAccessibility` / `AXEnhancedUserInterface` behaviour, ScreenCaptureKit exclusion filters, Vision OCR languages (Hindi support), AVSpeech voices, TCC permission behaviour, notarization requirements.
- **Web**: Next.js, R3F, drei, Motion, GSAP, Lenis versions, and confirm each license allows commercial use.

---

## 14. Non-functional requirements
- **Supported:** macOS 14 Sonoma or later, Apple Silicon (M1+). Intel is not supported.
- **Resource use:** idle CPU < 2%, idle RAM (app + brain, cloud mode) < 600 MB; local mode reports model RAM honestly in Settings.
- **Reliability:** brain crash → auto-restart → task resumes from its checkpoint; no data loss in the audit log.
- **Localization:** UI strings in English and Hindi (Devanagari). Spoken replies match the user's language.
- **Privacy defaults:** no audio stored by default; screen recordings only during runs, opt-in, with retention limits; nothing leaves the Mac in Local-only mode (verified with a network monitor during the `local_mode` suite).
- **Observability:** every task has a trace ID visible in Mission Control and the Console.

---

## 15. Assumptions and open questions
Proceed with these defaults unless the user says otherwise. Raise only the ones marked **(ask)** in `docs/PLAN.md` before Phase 0.
1. Apple Silicon only, macOS 14+. *(default)*
2. Distribution by direct download (Developer ID), not the Mac App Store, because the App Sandbox blocks the Accessibility API. **(ask: does the user have an Apple Developer account for signing/notarization?)**
3. Default brain mode = Hybrid. *(default)*
4. Sarvam + Anthropic as cloud defaults; Jev optional and off. **(ask: confirm API access to Sarvam, Anthropic, and Jev if wanted)**
5. Chrome is the primary browser for portal work (T3); Safari via AX only. *(default)*
6. Demo/test apps: bench apps, Notes, Finder, Chrome, Excel files via file I/O, WhatsApp Desktop (send = high risk). *(default)*
7. Website: waitlist first, download later. **(ask: waitlist or public download at launch?)**
8. Product name "VoxOS" pending a trademark check (other products use "Voxos"). **(ask: keep the name?)**
9. Any real-portal automation (GST, bank) is customer-run only. Tests use the mock portal.

---

## 16. Self-review: issues found and fixed while writing this PRD
1. **Tauri + Python → native Swift + Python.** For a Mac-only product, the Accessibility API, overlays, ScreenCaptureKit and Core ML are more reliable natively. Python stays for the AI.
2. **Speculative execution** was a speed feature that can hurt accuracy, so it is now off by default, T0-only, behind an eval gate.
3. **Own-window exclusion** was missing; without it the agent would read and click its own overlays.
4. **Electron/Chromium hidden accessibility trees** were not handled; `AXManualAccessibility` / `AXEnhancedUserInterface` are now in scope, with OCR/VLM for apps that expose nothing.
5. **User takeover during a run** was missing; it now pauses on physical input.
6. **Secure fields and Devanagari typing**: never type into secure fields; text entry uses AX `set_value` or clipboard-safe paste.
7. **Spreadsheet work through the GUI** is slow and error-prone; batch input/output now uses direct file I/O and never overwrites the input.
8. **Stale-state actions**: every action now carries a state hash and is refused if the screen changed.
9. **Laya confidence** is over-confident before calibration, so thresholds are conservative with a second opinion until Phase 8.
10. **Ollama defaults** (small `num_ctx`, model unloading) would quietly hurt plan quality and latency, so they are set explicitly.
11. **TCC permissions resetting** on every dev build blocks testing; a stable signing identity is required.
12. **Website honesty**: no invented metrics; placeholders fail the production build.
13. **Planner RL** is valuable but risky to build now, so it is design-only, outside any gate.
