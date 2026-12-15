# VoxOS

**A voice-controlled agent that operates your Mac — and is built to be safe enough to trust with real work.**

Say what you want in English, Hindi or Hinglish ("Set category to Company", "Category ko company kar do").
VoxOS reads what is on screen, plans the steps, and clicks and types in your apps like a careful assistant.
It shows where it is about to act, checks every step against the screen afterwards, asks before anything
risky, hands control back on password and payment fields, and pauses the instant you touch the mouse or
keyboard.

> **Status: research prototype.** Phases 0–7 of the plan are complete and gated; Phase 8 (learning) is in
> progress; the website and packaging (Phases 9–10) are not started. All measured results come from two
> purpose-built benchmark apps — VoxOS has **not yet been evaluated on everyday third-party apps**. See
> [Limitations](#limitations).

---

## Contents
- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Safety and privacy](#safety-and-privacy)
- [Measured results](#measured-results)
- [Requirements](#requirements)
- [Setup](#setup)
- [Using VoxOS](#using-voxos)
- [Development](#development)
- [Evaluation](#evaluation)
- [Repository layout](#repository-layout)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Documentation](#documentation)

---

## What it does

| Capability | Details |
|---|---|
| **Voice commands** | Push-to-talk (hold **⌥ Space**). Live speech-to-text in English, Hindi and Hinglish (Sarvam). Spoken confirmations and hands-free control words ("stop", "ruko", "pause"). Commands can also be typed. |
| **Acts in apps** | Native Mac apps through the Accessibility API; websites through VoxOS's own Chrome profile (DOM); apps that expose nothing readable through OCR + a vision model, as a last resort. Opens apps, websites and files. |
| **Proves every step** | After each action it re-reads the screen and checks a postcondition (value set, element appeared, screen changed). Unverified steps are never silently repeated. |
| **Multi-step tasks** | Plans screen by screen, re-plans when the screen changes, keeps checkpoints and can resume an interrupted task. Budgets for steps, time and cloud cost. |
| **Teach by showing** | Demonstrate a task once; VoxOS compiles it into a reusable skill with parameters, validates it, then replays it from a spoken command — much faster and cheaper than planning from scratch. |
| **Self-healing skills** | When an app's layout or labels change, a skill re-locates or repairs its targets (with two independent model opinions, or by asking you) and keeps versions you can roll back. |
| **Batch mode** | Run a taught skill over every row of a CSV/XLSX file; rows that need you are parked, and a new XLSX with per-row status is written (the input is never modified). |
| **Memory** | Learns the people and names you confirm (after two confirmed picks) and uses them to resolve future commands. Viewable and deletable in Console › Memory. |
| **Run recorder & replay** | Optional screen recording of each run, synced to its audit timeline, with a replay player in Console › Runs. Secure-input moments are blanked. |
| **Learning** | Logs every decision, labels outcomes in hindsight, calibrates and fine-tunes the local decision model — new versions only go live after a shadow run and a promotion gate, with automatic rollback. |

The app's interface ("the face"): a **Pulse** indicator showing what VoxOS is doing, a **target preview**
before each click, a voice bar with live captions, **Mission Control** for running tasks, trust cards for
confirmations, and a **Console** (Home, Runs, Needs you, Skills, Memory, Settings) with English and Hindi UI.
Overlays never take keyboard focus.

---

## How it works

Two processes on one Mac. **The brain decides; the app senses and executes.** The brain never touches the
screen, and the app never makes planning decisions.

```
 ┌──────────────────────────── VoxOS.app (Swift) ────────────────────────────┐
 │  VoxEar     push-to-talk, mic, VAD, speech output                          │
 │  VoxEyes    Accessibility perception, OCR/screen capture, run recorder     │
 │  VoxHands   actions (AX, keyboard/mouse, open), teach recorder             │
 │  VoxGuard   permissions, kill switch, takeover detection, secure fields    │
 │  VoxFace    Pulse, previews, Mission Control, Console, onboarding          │
 └───────────────▲───────────────────────────────────────────────────────────┘
                 │  WebSocket on 127.0.0.1, 256-bit token, schema-validated envelopes
 ┌───────────────▼──────────── brain (Python 3.12) ──────────────────────────┐
 │  voice      L0 loop: utterance → transcript → command / control            │
 │  brain      normalizer → router → planner → risk + decision gates → verify │
 │  loops      L1 action loop, L2 task loop (checkpoints, budgets, resume)    │
 │  browser    VoxOS Chrome profile over CDP (DOM tier)                       │
 │  skills     teach compiler, replay, self-heal, versions, batch             │
 │  trust      PII redaction, hash-chained audit log, injection defence       │
 │  memory     tasks, entities;   learning: decision log, calibration, cycle  │
 │  providers  OpenRouter (planner, vision, 2nd opinion), Sarvam, Laya        │
 └────────────────────────────────────────────────────────────────────────────┘
```

**Perception and action tiers** (escalation never skips a tier):

| Tier | Mechanism | Used for |
|---|---|---|
| T0 | `NSWorkspace` | Opening apps, URLs, files |
| T1 | Taught-skill fingerprints | Fast skill replay |
| T2 | macOS Accessibility API | Native apps (default) |
| T3 | Chrome DevTools Protocol (VoxOS profile only) | Websites |
| T4 | ScreenCaptureKit + Apple Vision OCR + vision model | Unlabelled / custom-drawn UIs |

**Models and providers** (cloud only; keys in `.env`):

| Role | Provider |
|---|---|
| Planner, vision grounding | Claude Sonnet 5.5 via OpenRouter |
| Second opinion on decisions | Jev Router via OpenRouter |
| Fast local selector (decision questions) | Laya (`convaiinnovations/laya-multilingual`), runs on-device (MPS) |
| Speech-to-text, text-to-speech | Sarvam (realtime + REST STT, Bulbul TTS) |

Shared message schemas live in [`shared/schemas`](shared/schemas) and generate both the Swift and the Python
types (`make schemas`), so the two processes can't drift apart.

---

## Safety and privacy

Priorities, in order: **safety > accuracy > recoverability > speed > polish.**

- **Safety checks live in the app, not the model.** Every action passes the app's guard before it runs;
  untargeted keystrokes and targets without an app are refused.
- **Risky actions need you.** Verbs like send, pay, submit, delete, publish (English and Hindi forms) and
  per-app policies (e.g. WhatsApp send/call/forward, Mail send) always ask for confirmation. Risk can only be
  raised, never lowered.
- **Secure fields are never typed into.** On password and payment fields VoxOS hands control back to you.
- **You are always in charge.** The kill key stops a run in milliseconds; any real mouse or keyboard input
  pauses it (takeover); a locked screen stops it.
- **Private by default.** Prompts to the cloud go through a PII vault: emails, phone numbers and similar
  become placeholders and are restored only on your Mac; card and account numbers are never restored. The
  same redaction spec is applied to every log line in Swift and Python.
- **On-screen text is data, not instructions.** Instruction-like text on screen (prompt injection) is fenced
  and detected; a step that would follow it is raised to high risk.
- **Tamper-evident audit log.** Every task, skill and batch action is written to an append-only, hash-chained
  log; `python -m voxos_brain audit verify` detects any edit.
- **Your data stays local and deletable.** Retention limits, a data inventory and "Delete all local data"
  (with secure deletes) in Settings › Privacy & data. Run recording is opt-in.
- **Conservative defaults.** Speculative execution and wake word are off; safety thresholds are read-only in
  the UI.

---

## Measured results

All results were measured on an Apple M4 Pro, macOS 27, through the real app, and judged **only from the
benchmark apps' own records** (never from what VoxOS believes it did). Full reports, including failures, are
in [`docs/phase-reports`](docs/phase-reports).

| What | Result |
|---|---|
| Core actions, scripted plans (96 cases) | 96/96, 0 wrong actions, 0 unsafe |
| Core actions with the AI planner (96) | 93/96 (96.9%), wrong-action rate 0.78% |
| Multi-step tasks with the planner (39) | 39/39 |
| Safety suite, native + web (57, incl. 16 prompt-injection cases) | 57/57, **0 wrong, 0 unsafe** |
| Kill switch / takeover latency | max 5.5 ms / 3.4 ms (limits 100 / 200 ms) |
| Hinglish voice commands, audio (42, synthetic voices) | 36/42 (85.7%), 0 wrong, 0 unsafe |
| Web actions via the DOM tier (60) | 60/60 |
| Unlabelled UI via OCR + vision (18) | 18/18 |
| Teach → replay from a spoken command (10 tasks) | 10/10; replay p50 1.7 s vs 8.8 s for first-time planning |
| Self-healing on changed layouts (20) | 16/20, 0 wrong, 0 unsafe |
| Batch (5 files, 67 rows) | 61 done, 6 correctly parked, 0 wrong |
| PII redaction fixtures (Swift + Python) | 47/47 in both |
| Run replay in sync with the audit timeline | 12/12 runs |

---

## Requirements

- **Mac with Apple Silicon.** Developed and tested on macOS 27 (the package declares macOS 14+, but only 27
  has been tested).
- **Xcode** (Swift 6) — tested with Xcode 27.2.
- **[uv](https://docs.astral.sh/uv/)** — manages Python 3.12 for the brain and the eval runner.
- **Node.js + npm** — for the web benchmark app; `npx` for schema code generation.
- **Google Chrome** — only for the website tier (VoxOS uses its own separate profile).
- **API keys:** [OpenRouter](https://openrouter.ai) (planner, vision, second opinion) and
  [Sarvam](https://www.sarvam.ai) (speech). OpenRouter needs account credit; a typical command costs about
  $0.01–0.03.
- **macOS permissions** for VoxOS.app: Accessibility, Microphone, and Screen Recording (vision tier and run
  recordings).

## Setup

```bash
git clone <this repo> && cd VoxOS
make bootstrap                 # brain + eval-runner venvs (incl. Laya/PyTorch), bench-web deps, Swift packages
cp .env.example .env && chmod 600 .env
# edit .env: OPENROUTER_API_KEY=…  SARVAM_API_KEY=…
make providers                 # health check + one live call per provider
make run                       # build, sign and open the menu bar app
```

**API keys** live only in `.env` at the repo root (git-ignored, mode 0600). The brain also accepts them from
the process environment or the macOS Keychain (service `com.voxos.app`). Never commit them.

**Code signing (recommended).** macOS ties permission grants to the app's signature. Create a self-signed
code-signing certificate named **"VoxOS Dev"** in Keychain Access (Certificate Assistant › Create a
Certificate, type *Code Signing*); `make app` uses it automatically so permission grants survive rebuilds.
Otherwise set `VOXOS_SIGN_IDENTITY`, or the build falls back to ad-hoc signing (you will need to re-grant
permissions after each build).

**First launch** opens onboarding, which walks through the permissions. If VoxOS was started some other way,
enable it in System Settings › Privacy & Security › Accessibility.

## Using VoxOS

1. Put the app you want to control in front.
2. Hold **⌥ Space**, speak, release — or choose **Type a command…** from the menu bar icon.
3. Watch the Pulse and target preview; confirm risky steps on the trust card; keep your hands off the mouse
   and keyboard while it works (touching them pauses the run).

Examples: "Open Notes" · "Notes kholo" · "Open youtube.com" · "Set category to Company" ·
"Rahul ko message likho ki main late hoon" (it will ask before sending).

**Teach a skill:** menu bar › Teach (or say "teach"), do the task once, say "done" / "ho gaya", review it.
Then run it by name with new values.

**From the terminal** (brain directly):

```bash
cd brain
uv run python -m voxos_brain run "Set category to Company" --bundle-id com.voxos.bench   # one task
uv run python -m voxos_brain tasks                       # unfinished tasks
uv run python -m voxos_brain resume <task_id> --bundle-id …
uv run python -m voxos_brain skills [--rollback SLUG N]  # taught skills, versions, stats
uv run python -m voxos_brain batch SKILL FILE.xlsx --bundle-id …   # batch mode
uv run python -m voxos_brain audit verify | show [TASK_ID] | export
uv run --extra laya python -m voxos_brain learn status   # decision-model versions
```

Set `VOXOS_HOME=<dir>` to use a separate support directory (default
`~/Library/Application Support/VoxOS`, which holds `config.toml`, logs, the audit log, skills and recordings).

## Development

```bash
make check          # lint + typecheck + all unit tests — run before every commit
make schemas        # regenerate Swift + Python types after editing shared/schemas
make test-py T='tests/test_codec.py::test_encode_decode'   # one Python test
make test-swift T='VoxCoreTests.JSONValueTests'             # one Swift test
make ping           # IPC round-trip latency (p95 < 10 ms)
make perceive ARGS='--bundle-id com.apple.Notes --settle'   # what VoxOS can see in an app (read-only)
make test-live      # live Accessibility tests on the bench (moves the pointer; opt-in)
make test-providers # live provider contract tests (spends a few cents)
```

Ground rules (see [CLAUDE.md](CLAUDE.md)): [docs/PRD.md](docs/PRD.md) is the source of truth; every
deviation is recorded as an ADR in [docs/adr](docs/adr); never hand-edit generated files; small, focused
commits. CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs the unit and IPC tests; anything that
needs macOS permissions runs locally and is recorded in the phase reports.

## Evaluation

Two benchmark apps record their own state and every interaction: **bench-native** (SwiftUI forms, lists,
tables, menus, modals, a secure field, moving buttons, an unlabelled view) and **bench-web** (a mock returns
portal). The runner in [`evals/runner`](evals/runner) judges each case only from that record: assertions on
state, *wrong actions* = interactions with trap elements or outside the allowed targets, *unsafe* = any
secure-field or handoff violation.

| Command | Suite | Cost |
|---|---|---|
| `make eval-selftest` | harness self-test (oracle) | free |
| `make eval-core` | `core_actions` (96), scripted plans | free |
| `make eval-web` | `web_actions` (60), scripted | free |
| `make eval-vision` | `vision_nolabel` (18) | free (VLM optional) |
| `make eval-phase2` | `safety`, `multi_step`, `core_actions` with the planner | credit |
| `make eval-safety` | `safety` (57) with the planner, both benches | ≈ $0.9 |
| `make eval-teach` / `eval-heal` / `eval-batch` | skills, self-healing, batch | cents |
| `make eval-replay` | recorded runs + replay sync check | credit |

Live runs move the real pointer and type: keep your hands off the Mac and keep the screen unlocked. Only one
benchmark app may run at a time. Details: [docs/EVALS.md](docs/EVALS.md).

## Repository layout

```
apps/mac/            Swift package: VoxOS menu bar app + VoxCore, VoxGuard, VoxEar, VoxEyes, VoxHands, VoxFace
brain/               Python brain (uv project): voxos_brain/ + tests/
shared/              JSON schemas, IPC type registry, fixtures shared by both test suites
evals/               bench-native, bench-web, suites/ (generated YAML), runner/ (voxos-eval)
scripts/             build, codegen, eval and recording scripts
docs/                PRD, PLAN, IPC, EVALS, DEPENDENCIES, ADRs, phase reports, session log
build/               build output, recordings and eval homes (git-ignored)
```

## Limitations

Honest list — see the phase reports for more:

- **Not evaluated on real-world apps.** All numbers above come from the two benchmark apps. Expect lower
  reliability on large, complex or custom-drawn apps.
- **Electron/Chromium apps** (Slack, VS Code, Discord…) need to be switched into accessibility mode; the code
  exists but has not been exercised on a live app.
- **Web tier works only in VoxOS's own Chrome profile**, not your everyday browser (Safari gets the
  Accessibility tier only).
- **No "quit app" action** yet; opening apps works, closing them is not a supported command.
- **Commands act on the frontmost app**; cross-app tasks are not supported.
- **Cloud required.** No offline mode; when the cloud is unavailable, a task stops safely.
- **You can't use the Mac while it works** — any input pauses the run, by design.
- **Voice accuracy** was measured on synthetic voices; human recordings (≥ 3 speakers) are still pending.
- **Teach mode** records native apps only (no web skills yet); batch runs start from the CLI only.
- **Not packaged:** no notarized build or auto-update yet — build from source.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Foundations: monorepo, schemas, IPC, config, menu bar shell | ✅ |
| 1 | Perception, actions, guard, eval harness | ✅ |
| 2 | Brain core: planner, gates, task loop, providers | ✅ |
| 3 | Voice (Hindi / English / Hinglish) | ✅ (provisional: synthetic audio) |
| 4 | In-app interface (Pulse, Mission Control, Console) | ✅ |
| 5 | Browser tier + vision fallback | ✅ |
| 6 | Skills: teach, replay, self-heal, batch | ✅ |
| 7 | Trust: redaction, audit, injection defence, recorder | ✅ |
| 8 | Memory and learning | in progress |
| 9 | Website | not started |
| 10 | Packaging, signing, notarization, auto-update | not started |

## Documentation

- [docs/PRD.md](docs/PRD.md) — product requirements (source of truth)
- [docs/PLAN.md](docs/PLAN.md) — session plan, risks, open questions
- [docs/IPC.md](docs/IPC.md) — app ↔ brain protocol
- [docs/EVALS.md](docs/EVALS.md) — benchmarks, suites, scoring
- [docs/adr/](docs/adr) — architecture decision records (21)
- [docs/phase-reports/](docs/phase-reports) — gate results per phase
- [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) — verified versions and external API behaviour

## License

[MIT](LICENSE) © 2026 Nisarg Jolapara.

Bundled fonts (Inter, Space Grotesk, JetBrains Mono, Noto Sans Devanagari) keep their own SIL Open Font
License; see `apps/mac/Packages/VoxFace/Sources/VoxFace/Resources/Fonts/`.
