# Phase 4 — In-app frontend: gate report (S9 + S10 + S10 follow-up)

**Status: PASSED (2026-12-08, S10 follow-up).** All four gate items pass. Flows A, B, C, D, H, I were run and
screen-recorded on this Mac with the real app, the real brain and the real planner on bench-native; the user's
part was played by a scripted user (answers through the face's own code path) and, for onboarding, an
accessibility driver clicking the real buttons. Still open, outside the gate: a human first-run, a VoiceOver
listen-through, a second display (none attached) and a full-screen app (see the end). Design: ADR-0012 (face),
ADR-0013 (Console, Settings, Onboarding).

## Gate criteria (PRD §12, Phase 4)
| Criterion | Result | Evidence |
|---|---|---|
| Flows A, B, C, D, H, I demonstrated in recorded runs | ✅ **Real bench, real planner, screen-recorded**: B, C (confirmed), C (declined), D, H, I — 6/6 pass (`make flows-bench`); A — the real menu-bar app's first launch, all 7 onboarding steps clicked through, live provider check green, first command run from onboarding on the bench (Category → Company). Also 6/6 through the real brain + real face against a fake target (`make flows`). | [stills](PHASE_4_bench_flows/stills/), [bench journals + rendered frames](PHASE_4_bench_flows/), [fake-target flows](PHASE_4_flows/); videos kept locally in `build/recordings/` (git-ignored: they capture the whole screen) |
| Overlays never steal focus (test) | ✅ Unit test (Pulse, target preview, voice bar, Mission Control, confirm card: none key or main, all non-activating, app not activated, frontmost unchanged). Real app `--face-selftest` 3/3 with another app in front. In the bench recordings the bench stays frontmost while cards and Mission Control are up; VoxOS activates the *target* app itself only to act (executor, by design) | `OverlayFocusTests`, [PHASE_4_face_selftest.json](PHASE_4_face_selftest.json) |
| 60 fps Pulse animation, < 2 % CPU idle | ✅ 119.8–120.1 fps on this 120 Hz display (every frame); idle CPU 0.01 % | [PHASE_4_face_selftest.json](PHASE_4_face_selftest.json) |
| Accessibility audit of VoxOS's own UI passes | ✅ 21 surfaces, 74 interactive elements, all labelled; with System Settings › Keyboard navigation on, **all 63 enabled controls take keyboard focus** (11 disabled ones can't, as everywhere in macOS); contrast ≥ 4.5:1; Reduce Motion: no animation in any Pulse state; never colour alone | [PHASE_4_a11y_audit.json](PHASE_4_a11y_audit.json), [PHASE_4_a11y_audit_keyboard.json](PHASE_4_a11y_audit_keyboard.json), `ThemeTests`, `ReduceMotionTests` |

## Real-bench flows (S10 follow-up, 2026-12-08)
Real brain (`VoiceService` → `TaskRunner`, Sonnet 5.5 planner, Laya + Jev second opinion), real VoxOS app
(`--attach-brain --face --face-record`: eyes, hands, guard, whole face), bench-native variant A.

| Flow | Command | Pulse on screen | Task statuses | Bench afterwards | Cost |
|---|---|---|---|---|---|
| A first run | 7 onboarding steps, then "Category ko Company kar do" typed in onboarding | done | → done | Category = Company | a few cents |
| B everyday | "Category ko Company kar do" | idle → planning → acting → planning → done → idle | running → planning → running → done | Category = Company | $0.015 |
| C risky, confirmed | "Delete this client using the actions menu" | … → needs you → acting → … → done | … → waiting_user → running → done | Delete pressed | $0.038 |
| C risky, declined | same | … → needs you → stopped | … → waiting_user → cancelled | nothing deleted ("Okay, I didn't do it.") | $0.032 |
| D handoff | "Fill name Asha Rao, then let me type the password, then save the form" | … → needs you (handoff) → … → needs you (confirm Save) → acting → done | … → waiting_user → planning → running → waiting_user → running → done | saved: Asha Rao, password set by the "user" (oracle), never typed by VoxOS | $0.021 |
| H pause + resume | "Fill name Neha Gupta, email … and category Firm in the form" | acting → **stopped** → planning → acting ×3 → done | running → **paused** → running → done | all three values | $0.010 |
| I cloud unreachable | "Category ko Company kar do" with the planner URL pointed at a closed port | planning → stopped, badge "planner unavailable" | → failed (`cloud_failed`) | unchanged | $0 |

Seen in the recordings: the target preview (Ember outline, "Step 1/1 · Set Category to Company" chip, dashed
trail from the Pulse), Mission Control stepping aside when the target lies under it and coming back with
"Done · verified" and the step's tier · confidence · latency, the confirm card with read-back and countdown, the
handoff card plus Mission Control's inline note, the Done card, the voice bar caption.

**Events during the runs (reported as they happened):**
- D's first attempt: the Mac's idle auto-lock fired mid-run; the guard paused the task (`screen_locked`)
  correctly, but the brain still planned the next round and asked a confirm question before honouring the
  pause (the app would have refused any action). **Fixed:** a stop now ends the task at the next round or step
  (`_check_budget`; regression test). The paused task was later resumed from the app (not by the script) and
  finished correctly. D was re-run cleanly with the display kept awake (`caffeinate`).
- Before C started, the IDE window was in front (brought forward by my frame previews between runs); about 14 s
  in, the executor activated the bench to act. Not an overlay.

## What was built
- **Face (S9, ADR-0012):** Pulse (7 states, Core Animation, follows the cursor), target preview (per display,
  "Step n/m" chip, trail), voice bar (mic-level waveform, Devanagari/Roman captions, chips), Mission Control
  (timeline with tier / confidence / latency, inline handoff, Pause / Resume / Stop, trace id, pill), trust cards
  (confirm with read-back and countdown, choice, handoff, done), menu bar (shape + colour glyph, Start listening,
  Type a command…, Pause all / Resume, Stop, Set up VoxOS…). Design tokens and bundled OFL fonts.
- **Console (S10, ADR-0013):** Home (measured stats only; "Hours saved: not measured yet"), Runs + detail, Needs you
  (open questions answerable inline; parked runs with Resume / Stop), Skills and Memory (honest "arrives with Phase
  6 / 8"), Settings (app prefs; providers with health, Keychain key entry and a check; the brain's settings from a
  registry, safety values read-only, advanced behind a toggle; hotkeys; permissions health; brain process; data).
- **Onboarding (flow A):** 7 steps with a hardware check; Local-only shown as unavailable (ADR-0007); browser step
  skippable until Phase 5.
- **Hindi UI strings** (Settings › Interface language), checked by a test.
- **Brain:** `planning` status, richer `task.update`, `request.closed`, `command.text`, `run.control`, `runs.query`,
  `config.get/set`, `providers.check`. **Bug fixed:** `BrainServer.request` used an arbitrary connection (set).

## Fake-target flows (S10: real brain + real face, fake target app, scripted planner)
| Flow | Pulse sequence | Task statuses | Frames | Final message |
|---|---|---|---|---|
| B everyday command | idle → planning → acting → planning → done → idle | running → planning → running → done | 8 | Done. |
| C risky, confirmed | planning → needs you → acting → planning → done → idle | … → waiting_user → running → done | 10 | Done. |
| C risky, declined | planning → needs you → stopped | … → waiting_user → cancelled | 7 | Okay, I didn't do it. Nothing was changed. |
| D handoff (password) | … acting → planning → needs you → planning → done → idle | … → waiting_user → planning → done | 12 | Name filled; you set the password. (the password was never typed by VoxOS) |
| H pause + resume | planning → acting → stopped → planning → acting → planning → done → idle | running → planning → running → paused → running → done | 10 | Done. |
| I cloud down | planning → stopped, badge "planner unavailable" | running → planning → failed (`cloud_failed`) | 4 | I stopped safely because the planning service is not reachable. Nothing was changed. You can resume this task later. |

Notes: flow I is the ADR-0007 behaviour (no local fallback: stop with an explanation and a degraded badge), not the
PRD's "automatic local fallback". In H the pause came from the Pause button path (guard trip + `run.control`);
"ruko" and Esc were measured in Phase 1/3.

## Measurements
| Item | Value | How |
|---|---|---|
| Idle CPU (Pulse breathing) | 0.01 % of one core | `getrusage` over 15 s, real app |
| Pulse animation frame rate | 119.8–120.1 fps (display 120 Hz) | presentation-layer change per display-link tick, 3 s per state (idle, planning, needs you) |
| Overlays on screen in the focus check | 5 panels (Pulse, target preview, voice bar, Mission Control, confirm card) | `--face-selftest` |
| A11y audit | 21 surfaces, 74 interactive elements, 0 findings | `--a11y-audit` |
| Tests | brain 318 passed (+23 opt-in skipped), runner 40, Swift all suites (VoxFace 28) | `make check` exit 0 |

## Honest caveats
- One early `--face-selftest` run (before activation was measured per phase) recorded VoxOS becoming active during
  the idle phase, before any interactive overlay was shown. After adding a 2 s nothing-on-screen phase and
  per-phase activation tracking, 3/3 runs showed no activation at all. The cause of the single event is not known.
- The screen was locked during S9/S10, which is why the first flow recordings used a fake target; the real-bench
  runs were made on 2026-12-08 with the Mac unlocked.
- Keys typed in the app are stored with the app's Keychain access list; the brain reads them with `security`,
  which may ask the user once (S1 design, unchanged).

## Still open (outside the gate)
1. A human first-run on a fresh account (the recorded run A used an accessibility driver).
2. A VoiceOver listen-through of the cards and the Console.
3. Overlays on a second display and over a full-screen app (F58; no second display was attached).
