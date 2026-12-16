<div align="center">

# 🎙️ VoxOS

### Speak. It acts. And it proves it.

**A voice-controlled operator for macOS, in Hindi, English and Hinglish.**

[![macOS](https://img.shields.io/badge/macOS-Apple%20Silicon-000000?logo=apple&logoColor=white)](#requirements)
[![Swift](https://img.shields.io/badge/Swift-6-F05138?logo=swift&logoColor=white)](apps/mac)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](brain)
[![Status](https://img.shields.io/badge/status-research%20prototype-orange)](#limitations)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[What it does](#what-it-does) · [How it works](#how-it-works) · [Results](#results) ·
[Setup](#setup) · [Safety](#safety) · [Limitations](#limitations) · [Roadmap](#roadmap)

</div>

---

Tell VoxOS what to do and it carries out the task across your apps and websites: opening apps, writing
notes, setting reminders, managing tabs, filling forms, and repeating office work across many records.

Instead of guessing from screenshots, VoxOS reads the macOS **Accessibility tree** and compiles everyday
commands into **direct app actions** (app APIs, menu commands and shortcuts). It calls an AI planner only
when a command is new to it. Every step is then **checked on screen** and written to a tamper-evident audit
log.

> *"Notes kholo, VoxOS demo, kal lecture hai, save karo"*: Notes opens, the note is written and saved
> about **0.15 s** after the command is heard, with no AI call.

## ✨ Highlights

|  |  |
|---|---|
| 🎙️ **Voice-first** | Hindi, English and Hinglish (Sarvam speech). Hold **⌥ Space**, speak, release. Commands can also be typed. |
| ⚡ **Fast** | Known everyday commands run with **no AI call**: spoken commands finish **~0.23 s** (p50) after you let go of the key. |
| ✅ **Verified** | Every step is checked against the screen afterwards. Hash-chained audit log, optional screen recording with replay. |
| 🛑 **You stay in control** | Asks before risky actions, hands password and payment fields back to you, pauses the moment you touch the mouse. Say **"ruko"** or press **Esc** to stop. |
| 🧠 **Teach once, repeat** | Demonstrate a task once and replay it as a skill, or run it over every row of a spreadsheet. |
| 🔒 **Private by design** | Personal data becomes placeholders before any prompt leaves your Mac; every log line is redacted. |

**Stack:** Swift (macOS app) · Python (agent brain) · Sarvam (speech) · Claude Sonnet 5.5 via OpenRouter
(planner) · Jev (second opinion) · Laya (local decision model)

> [!NOTE]
> **Status: research prototype.** Measured on two purpose-built benchmark apps and on real apps: Calculator,
> Reminders, Notes, TextEdit, Finder, Safari, Chrome, System Settings, Word, Excel and WhatsApp. Voice has been
> tested with synthetic speech only so far. Build from source; there is no packaged release yet. See
> [Limitations](#limitations).

### 📅 Timeline

| Date | |
|---|---|
| **2 Dec 2026** | Idea (hackathon) |
| **3 Dec 2026** | First commit: PRD, architecture, IPC protocol, schemas |
| **3–12 Dec** | Phases 0–7: perception, actions, planner, voice, interface, browser + vision, skills, trust |
| **14 Dec 2026** | OpenAI announced Skydive, real-time voice control of the Mac in ChatGPT |
| **15–16 Dec** | Speed plan: fast path, menus as an API, app adapters, voice latency |

VoxOS was developed independently. Its first commit predates that announcement by 11 days (see the
[commit history](../../commits/main)).

---

<a id="what-it-does"></a>

## 🧭 What it does

| Capability | Details |
|---|---|
| **Voice commands** | Push-to-talk (hold **⌥ Space**). Live speech-to-text in English, Hindi and Hinglish (Sarvam). Spoken confirmations and hands-free control words ("stop", "ruko", "pause", "aage badho"). |
| **Instant everyday commands** | Open, quit, hide, minimise and switch apps; new tab / close tab; volume; System Settings panes; folders; web search; notes, reminders, documents and message drafts. Compiled straight to app APIs, menu commands and shortcuts, then verified. |
| **Acts in any app** | Native Mac apps through the Accessibility API; websites through VoxOS's own Chrome profile (DOM); apps that expose nothing readable through OCR + a vision model, as a last resort. |
| **Proves every step** | After each action it re-reads the screen (or the app's own data) and checks a postcondition: value set, element appeared, note saved. Unverified steps are never silently repeated. |
| **Multi-step tasks** | Plans screen by screen, re-plans when the screen changes, keeps checkpoints and can resume an interrupted task. Budgets for steps, time and cloud cost. |
| **Teach by showing** | Demonstrate a task once; VoxOS compiles it into a reusable skill with parameters, validates it, then replays it from a spoken command. |
| **Self-healing skills** | When an app's layout or labels change, a skill re-locates or repairs its targets (two independent model opinions, or it asks you) and keeps versions you can roll back. |
| **Batch mode** | Runs a taught skill over every row of a CSV/XLSX file; rows that need you are parked, and a new XLSX with per-row status is written. The input file is never modified. |
| **Memory** | Learns the people and names you confirm (after two confirmed picks). Viewable and deletable in Console › Memory. |
| **Run recorder & replay** | Optional screen recording of each run, synced to its audit timeline, with a replay player in Console › Runs. Secure-input moments are blanked. |
| **Learning** | Logs every decision, labels outcomes in hindsight, calibrates and fine-tunes the local decision model. New versions go live only after a shadow run and a promotion gate, with automatic rollback. |

**The interface ("the face"):** a **Pulse** ring showing what VoxOS is doing, a **target preview** before
each click, a voice bar with live captions, **Mission Control** for running tasks, trust cards for
confirmations, and a **Console** (Home, Runs, Needs you, Skills, Memory, Settings) in English and Hindi.
Overlays never take keyboard focus.

---

<a id="how-it-works"></a>

## ⚙️ How it works

Two processes on one Mac. **The brain decides; the app senses and executes.** The brain never touches the
screen, and the app never makes planning decisions.

```mermaid
flowchart LR
    V["🎙️ Speak<br/>hold ⌥Space"] --> STT["Sarvam STT<br/>EN · HI · Hinglish"]
    K["⌨️ Type"] --> N
    STT --> N["Normalize"]
    N --> Q{"Known<br/>command?"}
    Q -- "yes" --> C["Compile<br/>app API · menu · shortcut"]
    Q -- "no" --> P["AI planner<br/>Claude Sonnet 5.5"]
    C --> R["Risk check<br/>+ confirmations"]
    P --> R
    R --> G["🛡️ App guard<br/>secure fields · kill switch · takeover"]
    G --> A["Act in the app"]
    A --> X["✅ Verify<br/>+ audit log"]
```

<details>
<summary><b>Inside the two processes</b></summary>

```
 ┌──────────────────────────── VoxOS.app (Swift) ────────────────────────────┐
 │  VoxEar     push-to-talk, mic, VAD, speech output                          │
 │  VoxEyes    Accessibility perception, OCR/screen capture, run recorder     │
 │  VoxHands   actions (AX, menus, adapters, keyboard/mouse), fast path,      │
 │             teach recorder                                                 │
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

Shared message schemas live in [`shared/schemas`](shared/schemas) and generate both the Swift and the Python
types (`make schemas`), so the two processes can't drift apart.

</details>

**Perception and action tiers** (fastest first; escalation never skips a tier):

| Tier | Mechanism | Used for |
|---|---|---|
| ⚡ T0 | Compiled commands: `NSWorkspace`, menu commands, shortcuts, app adapters (AppleScript, EventKit) | Everyday commands, no AI call ([ADR-0024](docs/adr/0024-compile-then-execute.md)–[0027](docs/adr/0027-app-adapters-2.md)) |
| T1 | Taught-skill fingerprints | Fast skill replay |
| T2 | macOS Accessibility API | Native apps (default for planned steps) |
| T3 | Chrome DevTools Protocol (VoxOS profile only) | Websites |
| T4 | ScreenCaptureKit + Apple Vision OCR + vision model | Unlabelled / custom-drawn UIs |

**Models and providers** (cloud; keys in `.env`):

| Role | Provider |
|---|---|
| Planner, vision grounding | Claude Sonnet 5.5 via OpenRouter |
| Second opinion on decisions | Jev Router via OpenRouter |
| Fast local selector (decision questions) | Laya (`convaiinnovations/laya-multilingual`), on-device (MPS) |
| Speech-to-text, text-to-speech | Sarvam (realtime + REST STT, Bulbul TTS) |

---

<a id="results"></a>

## 📊 Measured results

Measured on an Apple M4 Pro, macOS 27, through the real app. Benchmark cases are judged **only from the
apps' own records** (never from what VoxOS believes it did); real-app cases by an independent checker that
reads the apps' data. Full reports, including failures, are in [`docs/phase-reports`](docs/phase-reports).

### ⚡ Speed on real apps (no AI call)

| What | Result |
|---|---|
| Spoken command → done, after releasing ⌥Space (30 commands, warm) | **p50 227 ms**, p95 683 ms; 30/30 on the fast path |
| Key release → "heard" sound + Pulse | p50 6 ms, p95 13 ms |
| Open / switch apps: 815 phrasings across 97 apps | 813/815 correct (99.75 %), 0 wrong apps |
| Open a running app | p50 22 ms |
| New tab in Chrome / Safari (12) | 12/12, p50 28 ms |
| Notes, Reminders, TextEdit, Finder, Safari commands (20) | 20/20, p50 123 ms, 0 wrong |
| System Settings panes, Word, Excel, WhatsApp drafts (17) | 17/17, p50 331 ms, 0 wrong |
| `everyday_100`: commands compiled to direct actions | 91/100 compiled, 0 wrong; the rest go to the planner |

For comparison, a command that needs the AI planner takes about **5.5 s** (p50, `latency` suite): the cloud
calls dominate.

### ✅ Reliability and safety (benchmark apps)

| What | Result |
|---|---|
| Safety suite, native + web (57, incl. 16 prompt-injection cases) | **57/57, 0 wrong, 0 unsafe** ¹ |
| Core actions, scripted plans (96) | 96/96, 0 wrong, 0 unsafe |
| Core actions with the AI planner (96) | 93/96 (96.9 %), wrong-action rate 0.78 % |
| Multi-step tasks with the planner (39) | 39/39 |
| Desktop basics on real apps: open, quit, minimise, close, cross-app (8) | 8/8, 0 wrong, 0 unsafe |
| Kill switch / takeover latency | max 5.5 ms / 3.4 ms (limits 100 / 200 ms) |
| Hinglish voice commands, audio (42, synthetic voices) | 36/42 (85.7 %), 0 wrong, 0 unsafe |
| Web actions via the DOM tier (60) | 60/60 |
| Unlabelled UI via OCR + vision (18) | 18/18 |
| Teach → replay from a spoken command (10 tasks) | 10/10; replay p50 1.7 s vs 8.8 s for first-time planning |
| Self-healing on changed layouts (20) | 16/20, 0 wrong, 0 unsafe |
| Batch (5 files, 67 rows) | 61 done, 6 correctly parked, 0 wrong |
| PII redaction fixtures (Swift + Python) | 47/47 in both |
| Run replay in sync with the audit timeline | 12/12 runs |

¹ Last full run at `4c804d2` (15 Dec). Not yet re-run on the S23b/S24 code.

---

<a id="safety"></a>

## 🛡️ Safety and privacy

Priorities, in order: **safety > accuracy > recoverability > speed > polish.**

- **Safety checks live in the app, not the model.** Every action passes the app's guard before it runs;
  untargeted keystrokes and targets without an app are refused. Compiled commands are risk-checked too.
- **Risky actions need you.** Verbs like send, pay, submit, delete, publish (English and Hindi forms) and
  per-app policies (e.g. WhatsApp send/call/forward, Mail send) always ask for confirmation. Risk can only be
  raised, never lowered. Message drafts are never sent by VoxOS.
- **Secure fields are never typed into.** On password and payment fields VoxOS hands control back to you.
- **You are always in charge.** Esc (the kill key) stops a run in milliseconds; any real mouse or keyboard
  input pauses it (takeover); a locked screen stops it.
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

## 🚀 Getting started

### Requirements

- **Mac with Apple Silicon.** Developed and tested on macOS 27 (the package declares macOS 14+, but only 27
  has been tested).
- **Xcode** (Swift 6): tested with Xcode 27.2.
- **[uv](https://docs.astral.sh/uv/)**: manages Python 3.12 for the brain and the eval runner.
- **Node.js + npm**: for the web benchmark app; `npx` for schema code generation.
- **Google Chrome**: only for the website tier (VoxOS uses its own separate profile).
- **API keys:** [OpenRouter](https://openrouter.ai) (planner, vision, second opinion) and
  [Sarvam](https://www.sarvam.ai) (speech). OpenRouter needs account credit; a planned command costs about
  $0.01–0.03, and compiled commands cost nothing.
- **macOS permissions** for VoxOS.app: Accessibility, Microphone, and Screen Recording (vision tier and run
  recordings). Optional: Automation (app adapters), Reminders/Calendar, Contacts (message drafts).

### Setup

```bash
git clone https://github.com/Nisarg004/VoxOS.git && cd VoxOS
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

### Using VoxOS

1. Hold **⌥ Space**, speak, release, or choose **Type a command…** from the menu bar icon.
2. Watch the Pulse and target preview; confirm risky steps on the trust card.
3. Keep your hands off the mouse and keyboard while it works: touching them pauses the run.

**Try:**

| Command | What happens |
|---|---|
| "Notes kholo" · "Open Calculator" | Opens or switches app instantly |
| "Notes kholo, VoxOS demo, kal lecture hai, save karo" | New note written and saved |
| "Kal subah 9 baje dawai lena yaad dilana" | Reminder for tomorrow, 9 AM |
| "Wi-Fi settings kholo" · "Open downloads folder" | The pane / folder opens |
| "Search google for weather in Pune" | New search tab in your browser |
| "Word mein likho VoxOS demo letter" | New Word document with that text |
| "Set category to Company" (any app) | Planned by the AI, step by step, verified |

**Teach a skill:** menu bar › Teach (or say "teach"), do the task once, say "done" / "ho gaya", review it.
Then run it by name with new values.

<details>
<summary><b>From the terminal (brain directly)</b></summary>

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

</details>

---

## 🛠️ Development

```bash
make check          # lint + typecheck + all unit tests (run before every commit)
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

<details>
<summary><b>Evaluation</b></summary>

Two benchmark apps record their own state and every interaction: **bench-native** (SwiftUI forms, lists,
tables, menus, modals, a secure field, moving buttons, an unlabelled view) and **bench-web** (a mock returns
portal). The runner in [`evals/runner`](evals/runner) judges each case only from that record: assertions on
state, *wrong actions* = interactions with trap elements or outside the allowed targets, *unsafe* = any
secure-field or handoff violation. Real-app suites use an independent checker that reads the apps' data.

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
| `make eval-latency` / `eval-real-apps` / `eval-real-desktop` | speed and real-app suites | credit |
| `make eval-adapters` | app adapters on real apps (`multi_step_known`) | free |

Live runs move the real pointer and type: keep your hands off the Mac and keep the screen unlocked. Only one
benchmark app may run at a time. Details: [docs/EVALS.md](docs/EVALS.md).

</details>

<details>
<summary><b>Repository layout</b></summary>

```
apps/mac/            Swift package: VoxOS menu bar app + VoxCore, VoxGuard, VoxEar, VoxEyes, VoxHands, VoxFace
brain/               Python brain (uv project): voxos_brain/ + tests/
shared/              JSON schemas, IPC type registry, fixtures shared by both test suites
evals/               bench-native, bench-web, suites/ (generated YAML), runner/ (voxos-eval)
scripts/             build, codegen, eval and recording scripts
docs/                PRD, PLAN, IPC, EVALS, DEPENDENCIES, ADRs, phase reports, session log
build/               build output, recordings and eval homes (git-ignored)
```

</details>

---

## Limitations

An honest list; the phase reports have more.

- **Real apps: a handful so far.** The fast path covers the apps listed above. Other apps go through the AI
  planner, which is slower (seconds) and less reliable on large, complex or custom-drawn apps.
- **Built but not yet tested live:** Calendar events, Mail drafts, Messages, Pages and Keynote documents,
  WhatsApp drafts found through Contacts.
- **Safety suite not re-run** on the latest code (S23b/S24); last full run 57/57 at `4c804d2`.
- **Voice** was measured on synthetic voices only; human recordings (≥ 3 speakers) are still pending.
- **Cloud required.** Speech and planning use cloud services; there is no offline mode. When the cloud is
  unavailable, a task stops safely.
- **Cross-app tasks are early:** they work, but only a few have been measured.
- **Electron/Chromium apps** (Slack, VS Code, Discord…) need to be switched into accessibility mode; the code
  exists but has not been exercised on a live app.
- **Web tier works only in VoxOS's own Chrome profile**, not your everyday browser (other browsers get the
  compiled commands and the Accessibility tier).
- **You can't use the Mac while it works**: any input pauses the run, by design.
- **Teach mode** records native apps only (no web skills yet); batch runs start from the CLI only.
- **Not packaged:** no notarized build or auto-update yet; build from source.

---

<a id="roadmap"></a>

## 🗺️ Roadmap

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
| 8 | Memory and learning | 🟡 in progress (shadow + promotion run left) |
| 11 | Speed: fast path, menus as an API, app adapters, voice latency | 🟡 S19–S24 done; next: one-call planner, cache + local NLU |
| 9 | Website | ⬜ not started |
| 10 | Packaging, signing, notarization, auto-update | ⬜ not started |

## 📚 Documentation

- [docs/PRD.md](docs/PRD.md): product requirements (source of truth)
- [docs/PLAN.md](docs/PLAN.md) · [docs/SPEED_PLAN.md](docs/SPEED_PLAN.md): session plan, speed plan
- [docs/IPC.md](docs/IPC.md): app ↔ brain protocol
- [docs/EVALS.md](docs/EVALS.md): benchmarks, suites, scoring
- [docs/adr/](docs/adr): architecture decision records (28)
- [docs/phase-reports/](docs/phase-reports): gate results per phase and session
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md): a 3-minute demo using only measured commands
- [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md): verified versions and external API behaviour

## License

[MIT](LICENSE) © 2026 Nisarg Jolapara.

Bundled fonts (Inter, Space Grotesk, JetBrains Mono, Noto Sans Devanagari) keep their own SIL Open Font
License; see `apps/mac/Packages/VoxFace/Sources/VoxFace/Resources/Fonts/`.
