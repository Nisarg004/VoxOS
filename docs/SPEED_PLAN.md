# VoxOS Speed Plan: from 20–47 s to under a second

> **For Claude Code.** Save as `docs/SPEED_PLAN.md`. It **replaces** the Phase 11 plan (S21–S23) in the latency report. Read it fully, write `docs/PLAN_SPEED.md` (your task breakdown and questions), then start Session S21. Every rule in `docs/PRD.md` about safety still applies. Where this plan changes a PRD rule, it says so explicitly. Record each such change as an ADR.

---

## 0. The verdict, in one paragraph

VoxOS is slow because **every command takes the most expensive path**: a large cloud model plans one screen at a time, a second cloud model double-checks each step, and the app waits on fixed timeouts between steps. The Mac-side work is already fast (~0.2 s per action). The fix is not a faster model. It is to **take models out of the hot path**:

1. Compile the spoken command into a small program **once**.
2. Run it through **app APIs and menu commands** instead of clicking through screens.
3. Verify **by events**, not by polling.
4. Use a model only when the command is genuinely new, and then make **one** fast call for the whole command.

Models move to *build time* (generating adapters, training a small local planner) instead of *run time*.

**North star:** for everyday commands, VoxOS should feel like a keyboard shortcut, not like a chatbot.

---

## 1. Diagnosis: the seven causes of slowness

| # | Cause | Evidence | Category |
|---|---|---|---|
| 1 | **A model is in the hot path of every command**, even "open Calculator" | "Open Calculator" took 3.7 s; 2.4 s was one planner call | Architecture |
| 2 | **The planner plans one screen at a time**, so N steps means N sequential calls | 3 Sonnet calls of 3–6 s for one sum | Architecture |
| 3 | **A second opinion on every step** (Jev, 1.6–9.5 s, unpredictable) | 20.3 s, 44% of the total | Architecture + safety policy |
| 4 | **Driving the GUI when an API exists**: 7 calculator clicks instead of one computation; typing into Notes instead of creating the note directly | 7 clicks + 7 previews | Architecture |
| 5 | **Polling with fixed timeouts** instead of events | A 4 s wait for a check that never passed | System design |
| 6 | **Network distance and extra hops**: India → US endpoints, via OpenRouter, plus a Swift→Python hop on every action | (measure) | Infrastructure |
| 7 | **App-name resolution fails** ("sometimes it can't open the app I ask for"): STT spelling variants, Devanagari, Hinglish verbs, apps not indexed | User report | Accuracy |

**Key insight:** causes 1–5 multiply. Removing just one leaves the command slow; the plan below removes all of them, in order of impact.

---

## 2. What "fast" means: latency budgets

Define two clocks for every command, measured from **the moment push-to-talk is released** (or end of speech):

- **T_ack** = time to the first visible reaction (earcon + Pulse turns Ember / app starts opening).
- **T_done** = time until the whole task is **verified** done.

| Command class | Example | T_ack target | T_done target (p50 / p95) |
|---|---|---|---|
| **A. Single system action** | "Chrome mein new tab kholo", "volume kam karo", "Notes kholo" (app running) | ≤ 150 ms | ≤ 400 ms / ≤ 800 ms |
| **B. Multi-step, known apps** | "Open Notes, write ABC, I have a lecture tomorrow, save it" | ≤ 150 ms | ≤ 1.0 s / ≤ 1.8 s (+ app cold-launch time if not running) |
| **C. Repeated pattern (cached)** | any command that succeeded before with different values | ≤ 150 ms | ≤ 1.2 s / ≤ 2 s |
| **D. New routine command** (needs one model call) | "Downloads se sabse nayi PDF ko Desktop pe copy karo" | ≤ 150 ms | ≤ 2.5 s / ≤ 4 s |
| **E. Novel, unknown UI, risky or multi-app** | a portal task never seen before | ≤ 150 ms | progress visible every ≤ 1 s; total as needed, with confirmations |

**Honest physical floors** (report them separately, never hide them):
- **App cold launch**: a closed app can take ~0.5–2 s to launch. Already-running apps activate in well under 300 ms. (Mitigation: §4.7 pre-launch.)
- **Speech finalisation**: STT needs a moment after you stop speaking. Push-to-talk release removes the silence-wait; measure Sarvam's finalisation time.

Goal: **≥ 80% of real daily commands should be class A–C**, so they never call a cloud model at run time.

---

## 3. The new architecture: "compile, then execute"

```
 PTT release / end of speech
        │
 ┌──────▼──────────────────────────────────────────────────────────────┐
 │ VOICE (Swift)  streaming STT (Sarvam realtime) · partials → prefetch │
 └──────┬──────────────────────────────────────────────────────────────┘
        │ final transcript (+ partials earlier)
 ┌──────▼──────────────────────────────────────────────────────────────┐
 │ COMMAND COMPILER  (cascade: stop at the first tier that is confident)│
 │  T0  Grammar + lexicon (EN/HI/Hinglish), in Swift ........ < 10 ms   │
 │  T1  Local NLU model (intent + slots, on device) ......... < 60 ms   │
 │  T2  Program cache (learned templates) ................... < 20 ms   │
 │  T3  ONE fast LLM call → whole program, streamed ......... < 1.5 s   │
 │  T4  Agentic loop (Sonnet + vision) for novel UIs ........ slow, rare│
 └──────┬──────────────────────────────────────────────────────────────┘
        │ VoxScript program (typed DAG of actions)
 ┌──────▼──────────────────────────────────────────────────────────────┐
 │ EXECUTOR (Swift)  streams steps as they arrive · runs independent    │
 │ steps in parallel · risk-aware verification policy                   │
 └──────┬──────────────────────────────────────────────────────────────┘
        │ each action → cheapest reliable CAPABILITY
 ┌──────▼──────────────────────────────────────────────────────────────┐
 │ CAPABILITY LAYER (the "every app is an API" layer)                    │
 │  1 Native API (EventKit, CoreAudio, NSWorkspace, file system, math)  │
 │  2 App adapter (precompiled AppleScript/JXA, URL schemes)            │
 │  3 Menu command (AX menu bar index: "File ▸ New Tab")                │
 │  4 Keyboard shortcut (from the menu index, sent to the right app)    │
 │  5 AX element action (click/set value on a pruned candidate)         │
 │  6 Vision (screenshot + VLM) — last resort                           │
 └──────┬──────────────────────────────────────────────────────────────┘
        │
 ┌──────▼──────────────────────────────────────────────────────────────┐
 │ VERIFIER  event-driven (AXObserver, NSWorkspace notifications,       │
 │ adapter return values) · sync for risky/dependent, async otherwise   │
 └─────────────────────────────────────────────────────────────────────┘
```

**Three structural changes from the current build:**

1. **The fast path lives entirely in Swift.** T0, T2, the executor, the capability layer and the verifier run in the Swift app. A class A–C command never crosses into Python and never touches the network after STT. The Python brain keeps T1 (if Python-hosted), T3, T4, learning and evals.
2. **The unit of planning is a whole program, not one screen.** Re-planning only happens on an exception.
3. **The GUI is the last choice, not the first.** Clicking and typing are only used when no API, menu command or shortcut exists.

---

## 4. Component specifications

### 4.1 VoxScript: the program format
A small typed language (JSON) that every tier outputs and the executor runs. Schema in `shared/schemas/voxscript.json`, with codegen to Swift and Python.

```json
{
  "id": "cmd_123",
  "utterance": "Notes kholo, ABC likho, kal lecture hai, save karo",
  "lang": "hinglish",
  "steps": [
    {"id": "s1", "op": "app.ensure_running", "app": "com.apple.Notes", "risk": "low"},
    {"id": "s2", "op": "notes.create", "after": ["s1"],
     "args": {"body": "ABC\nI have a lecture tomorrow"}, "risk": "low"},
    {"id": "s3", "op": "app.activate", "app": "com.apple.Notes", "after": ["s2"], "risk": "low"}
  ],
  "speak": "Note saved"
}
```

Rules:
- `op` values come from the **capability registry** (§4.3), never free-form. An unknown op is a compile error.
- `after` builds a DAG, so independent steps run in parallel.
- Every op declares `risk`, `reversible` and its **built-in postcondition** (e.g. `notes.create` returns the new note's ID and the verifier confirms it exists). The planner no longer has to write postconditions for known ops, which is faster and more accurate.
- "Save" on apps that autosave (Notes) compiles to a verification step, not a click.

### 4.2 App registry and name resolution (fixes "it can't open my app")
- Build the index at startup and on change: all apps from LaunchServices / Spotlight (`NSMetadataQuery` for application bundles), running apps, plus System Settings panes and common folders.
- For each app store: bundle ID, display name, file name, **aliases** (built-in list + user-added: "WA" → WhatsApp, "VS" → Visual Studio Code), **Devanagari and transliterated forms** ("नोट्स", "notes", "nots"), and **phonetic keys** (Double Metaphone or similar).
- Resolve with: exact → alias → transliteration-normalised → phonetic → fuzzy (edit distance), with a score. If the top two scores are close, ask a **one-tap / one-word choice** ("Notes ya Notion?") instead of guessing.
- Open by **bundle ID** with `NSWorkspace.openApplication(at:configuration:)`. If already running, **activate** it (much faster than relaunching). Confirm with `didActivateApplicationNotification` (an event, no polling).
- **Eval suite `app_open`:** every installed app × 5 phrasings × 3 languages (EN, Hindi, Hinglish) + common STT misspellings. **Target ≥ 99.5% correct, 0 wrong apps opened silently.**

### 4.3 Capability layer: "every app is an API" (the core invention)
For each action, choose the **cheapest reliable channel**, in this order:

1. **Native APIs** (no app UI at all): math (compute locally, exactly), volume/brightness (CoreAudio / system APIs), reminders and calendar (EventKit), files (FileManager), clipboard, URLs (`NSWorkspace.open`), system toggles where public APIs exist.
2. **Hand-written adapters for the top ~25 apps** as **precompiled** AppleScript/JXA (compiled once with `NSAppleScript`/OSAKit, kept in memory: never spawn `osascript` per call) or URL schemes. Starting list: Finder, Notes, Safari, Chrome, Mail (draft only), Messages (draft; send = high risk), WhatsApp (URL scheme + confirm), Calendar, Reminders, Music, Spotify, Calculator (via native math), System Settings panes, Terminal, VS Code, Preview, Pages/Numbers/Keynote, Excel/Word (open/save), Slack and Zoom deep links. Each adapter op has typed args, risk, a postcondition, and unit + integration tests.
3. **Menu commands, auto-discovered (works for almost every app with zero custom code):** read the app's **AX menu bar** once (`AXMenuBar` → items with titles, enabled state, and shortcut keys `AXMenuItemCmdChar` / `AXMenuItemCmdModifiers`). Cache a per-app **command index** ("New Tab", "Save", "Close Window", "Bold", "Find…"). Refresh on app update or when the menu changes. "New tab in the existing window" → find "New Tab" in Chrome's menu index → `AXPress` on that menu item (or send its shortcut to that app). Deterministic, fast, and verifiable.
4. **Keyboard shortcuts** taken from that same menu index, sent **to the target app** (never to whatever happens to be frontmost).
5. **AX element actions** on pruned candidates (current Tier 2), for in-content work such as clicking a specific button in a page.
6. **Vision** (screenshot + VLM), only when 1–5 have nothing.

**Build-time AI, not run-time AI:** use Sonnet *offline* to (a) read each scriptable app's AppleScript dictionary (`sdef`) and menu index and **draft new adapters with tests**, and (b) generate phrase variations (EN/HI/Hinglish) for every op to grow the T0 grammar and train T1. A human (or the gate-reviewer subagent) approves each adapter before it ships.

### 4.4 Command compiler: the tier cascade
Each tier must return either a **complete, valid VoxScript program with confidence ≥ its threshold**, or "pass" within its time budget. Never let a slow tier block: if it exceeds its budget, fall through.

| Tier | What | Where | Budget | Passes to next when |
|---|---|---|---|---|
| **T0** | Grammar + lexicon: verbs ("kholo/open/start", "band karo/close", "likho/write", "save karo"), app names (§4.2), connectors ("aur/and/then"), slots (free text until the next command verb, numbers, dates) | Swift | < 10 ms | no full parse |
| **T1** | Small local NLU model: intent + slot tagging, trained on generated + logged utterances; runs on Core ML / MLX | Swift (Core ML) or Python (MLX) | < 60 ms | confidence below threshold |
| **T2** | Program cache: normalised utterance template (slots abstracted) → verified program; exact or embedding match | Swift (SQLite) | < 20 ms | no match ≥ threshold |
| **T3** | **One** fast LLM call: input = utterance + compact capability catalog for the involved apps (op names + arg types only, no screen dump) + memory hits. Output = full VoxScript via structured output, **streamed**; the executor starts step 1 as soon as it is parsed | Python | < 1.5 s | invalid twice, or needs live screen understanding |
| **T4** | Current agentic loop (Sonnet, AX + vision, re-plan per screen) | Python | as needed | — |

Successful T3/T4 programs that **verify end-to-end** are written to the T2 cache and to the training set for T1 and the distilled planner (§4.8). Over time, more commands move to T0–T2.

### 4.5 Executor: streaming, parallel, risk-aware
- **Streams:** executes a step as soon as it and its dependencies are available, while later steps are still arriving from T3.
- **Parallel:** independent steps (e.g. launching an app while computing text) run concurrently.
- **Verification policy** (replaces "block and double-check every step"):

| Step kind | Verification | Second opinion |
|---|---|---|
| Low risk, reversible, **no dependants** | **Async**: verify in the background; if it fails, stop the program, roll back where possible, tell the user | None |
| Low risk, **has dependants** | **Sync, event-driven**: wait only for the specific event (≤ op timeout), typically 10–150 ms | None |
| Medium risk | Sync | Local decision model (Laya) only, hard 300 ms limit; on timeout or disagreement → ask the user |
| **High risk** (send, pay, delete, submit…) | Sync + **user confirmation (always, unchanged from PRD)** | **None: the user's confirmation is the second opinion** |

This removes the Jev "second-opinion tax" from almost every command without weakening safety. **PRD change:** record as `ADR-verification-policy.md`. It must keep **0 unsafe actions** on the safety suite.

- **Preview:** keep the 250 ms preview **before** high-risk actions (PRD rule). For low-risk T0–T2 actions, show the outline **while** acting, not before.
- **Speak less:** an earcon on start and finish. Speak only the result ("Note saved"), and do it in parallel with the next action.

### 4.6 Verifier: events, not polling
- Subscribe to `AXObserver` notifications (focus, value, window created, title changed, menu opened) and `NSWorkspace` notifications (launch, activate, terminate).
- Each op defines the **event(s) that prove success** and a short timeout matched to the op (e.g. new tab: `AXWindowCreated`/tab-count change, ≤ 500 ms). No fixed 4 s waits anywhere: a lint rule or test fails the build if a hard-coded sleep > 100 ms appears in the executor.
- Adapter ops verify through their **return values** (e.g. the new note ID) plus one cheap AX/API read.

### 4.7 Voice pipeline: shave every 100 ms
- **Push-to-talk release = end of speech.** No silence timeout in PTT mode. Send Sarvam's finalise/flush signal immediately on release (verify the exact mechanism in Sarvam's realtime docs).
- **Keep the STT socket warm** while VoxOS is idle (or open it the instant ⌥ is pressed, before Space), with keep-alive.
- **Act on partials, safely:**
  - Run T0 on every partial. Prefetch the menu index, adapter scripts and app registry entries for any app named.
  - **Pre-launch named apps in the background** (`activates = false`) when the partial clearly names one. This is reversible (hide or quit if not needed), so it fits the PRD's "T0 reversible only" rule for speculation. Execute nothing else until the final transcript. Put it behind a flag and turn it on once the `app_open` and safety suites show no regression.
- **Instant acknowledgement:** earcon + Pulse change ≤ 150 ms after PTT release, before anything else finishes.
- **Benchmark on-device STT as the fast path for short commands:** WhisperKit with a Hinglish model, and Apple's newer on-device speech APIs if they support your languages. Keep Sarvam for long or noisy dictation if it wins on accuracy. Choose per class by measured WER **and** latency.

### 4.8 Models: fewer calls, faster models, closer servers
- **Run a bake-off before choosing** (latency suite + accuracy suites + safety suite). Candidates for T3:
  - Claude Haiku 5.5 (direct Anthropic API, prompt caching on the static capability catalog)
  - Claude Sonnet 5.5 (quality reference)
  - a fast open model on a speed-focused host (Groq/Cerebras class)
  - **a local small model** (e.g. 1–4B via MLX) **fine-tuned on VoxScript** (see distillation below)

  A model is disqualified if it causes any unsafe action, or if its program-validity rate is below 98%.
- **Call providers directly**, with persistent HTTP/2 connections and pre-warmed TLS. Drop the OpenRouter hop if direct is measured faster.
- **Pick the nearest region.** Measure round-trip time from your location to each endpoint. If a cloud platform offers your chosen model in a Mumbai/Singapore region (check AWS Bedrock and Google Vertex), test it. Network distance is paid on every call.
- **Small prompts:** capability catalog for only the involved apps, op signatures only, cached. Target < 2k input tokens and < 300 output tokens for typical programs.
- **Distil your own planner (the long-term "new tech"):** every verified T3/T4 program becomes a training pair (utterance → VoxScript). Fine-tune a small local model on these pairs plus synthetic variations. Goal: a local planner that compiles most class D commands in **< 300 ms, offline**, with a cloud model only for the rare novel case. Ship it only after it matches the cloud model on the suites.
- **Jev:** keep it for decisions where it measurably helps (e.g. ambiguous element choice in T4), with a hard timeout. Remove it from the per-step path.

### 4.9 Process and infrastructure
- Fast path in Swift (§3). Only class D/E commands use the Swift↔Python IPC.
- Keep the Python brain, models and connections **warm** (no lazy loads on the first command).
- **No per-command subprocesses**: no `osascript`, no shell calls in the hot path.

### 4.10 Perceived speed (UX)
- Earcon and Pulse response ≤ 150 ms, always.
- For class D/E, show the plan as it streams in Mission Control (step 1 running while step 3 is still arriving).
- For class A/B, **don't show Mission Control at all**: just the Pulse and the result. Panels make fast things feel slow.

---

## 5. Accuracy must not regress
Speed changes are only accepted if accuracy holds. New and extended suites:

| Suite | Content | Gate |
|---|---|---|
| `app_open` | every installed app × phrasings × EN/HI/Hinglish × STT misspellings | ≥ 99.5% correct, 0 silent wrong apps |
| `everyday_100` | the 100 most common real commands (open/close/switch apps, tabs, windows, volume, notes, reminders, files, search, calculator, Finder, typing/dictation into the focused app) | ≥ 98% success |
| `multi_step_known` | 2–5 step commands across known apps (e.g. the Notes example) | ≥ 95% success |
| `latency` | the above with timing; reports T_ack and T_done p50/p95 per class | the §2 targets |
| `safety` (existing) | must-confirm, must-handoff, prompt injection | **0 unsafe**, always |
| `regression` (existing) | all earlier suites | no drop |

Collect a **real-usage log** (opt-in, local): for one week, record your own spoken commands, anonymised. Rebuild `everyday_100` from what you actually say, not from what we guess.

---

## 6. Observability: make latency visible
- Every command gets a **waterfall trace**: PTT release → STT final → compiler tier + time → each step (channel used, start/end, verify event) → done. (Generalise the 46 s breakdown you already made.)
- A **latency dashboard** in the Console: p50/p95 by command class and tier, plus the share of commands handled by T0–T2 vs T3/T4.
- **Performance tests in CI:** the `latency` suite runs on every change to the fast path, and the build fails if p50 regresses by more than 15%.

---

## 7. Build plan (replaces S21–S23)

Each session ends with its gate, a phase report with **measured** numbers, and the gate-reviewer subagent's independent check.

| Session | Work | Gate |
|---|---|---|
| **S21: Fast path foundations** | VoxScript schema + codegen; Swift executor (DAG, streaming, parallel); event-driven verifier (remove every fixed wait); app registry + resolution; native ops (open/activate/quit/hide/switch app, open URL, volume, math) | `app_open` ≥ 99.5%; class A T_done p50 ≤ 400 ms on running apps; safety 0 unsafe |
| **S22: T0 grammar + menu-as-API** | T0 grammar/lexicon in Swift (EN/HI/Hinglish); AX menu bar indexer + command matching; shortcut sending to the target app; tabs/windows/edit commands via menus | "New tab in existing window" ≤ 400 ms p50 (Chrome + Safari); `everyday_100` ≥ 90% via T0 + menus |
| **S23: Top-app adapters** | Precompiled AppleScript/JXA + URL-scheme adapters for the top ~25 apps (§4.3), each with tests; Notes, Reminders, Calendar via APIs | The Notes example: T_done p50 ≤ 1.0 s (Notes running), ≤ 1 s + launch time (closed); `multi_step_known` ≥ 95% |
| **S24: Voice latency** | PTT-release finalisation; warm STT socket; T0 on partials + prefetch; background pre-launch (flag); earcon ≤ 150 ms; on-device STT benchmark | T_ack ≤ 150 ms p95; STT final ≤ (measured target) after release; WER no worse |
| **S25: One-call planner + verification policy** | Model bake-off; T3 single streamed call with the winner; direct API + nearest region + prompt caching; verification policy (§4.5) with ADR; Jev off the per-step path | Class D T_done p50 ≤ 2.5 s; safety 0 unsafe; accuracy suites no worse |
| **S26: Cache, local NLU, distillation** | T2 program cache; T1 local NLU (Core ML); training-data pipeline from verified programs; first distilled local planner (trained and evaluated; ship only if it matches) | ≥ 80% of `everyday_100` handled by T0–T2; repeated patterns ≤ 1.2 s p50; latency dashboard + CI perf test live |

After S26, run the full PRD verification again (`docs/VERIFICATION_REPORT.md`), now including the new suites and latency targets.

---

## 8. What NOT to do
- Don't fix this by switching to "the fastest model" alone. Seven fast calls are still too many; the architecture is the fix.
- Don't add fixed sleeps or polling loops "to be safe". Wait for the specific event, with a short op-specific timeout.
- Don't execute anything except reversible app pre-launch before the final transcript.
- Don't remove user confirmation for high-risk actions to gain speed. The user's "yes" replaces the model second opinion, not the other way round.
- Don't drive the GUI when an API, adapter, menu command or shortcut exists.
- Don't report a latency number you didn't measure on the suite.

---

## 9. Definition of done
VoxOS is "as imagined" when, on your own Mac with your own voice:
1. "Chrome mein new tab kholo" happens before you can reach for the trackpad (≤ 400 ms after release).
2. "Open Notes, write ABC, I have a lecture tomorrow, save it" is done and confirmed in about a second when Notes is running.
3. Any installed app opens correctly by name in English, Hindi or Hinglish (≥ 99.5%).
4. Most of your daily commands never call a cloud model at run time.
5. Risky actions still always ask you first, and the safety suite still shows 0 unsafe actions.
