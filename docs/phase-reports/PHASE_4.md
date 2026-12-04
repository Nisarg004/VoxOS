# Phase 4 — In-app frontend: gate report (S9 + S10)

**Status: NOT PASSED YET — 3 of 4 gate items pass; "flows demonstrated in recorded runs" is partly met
(2026-12-05, S10).** The face, Console, Settings and Onboarding are built and tested; the recorded flows ran through
the real brain and the real face against a fake target with a scripted planner, because the screen was locked
for most of both sessions. Screen recordings of the flows on real apps, and a fresh-user onboarding run, need the
user at an unlocked Mac (see "To close the gate"). Design: ADR-0012 (face), ADR-0013 (Console, Settings,
Onboarding).

## Gate criteria (PRD §12, Phase 4)
| Criterion | Result | Evidence |
|---|---|---|
| Flows A, B, C, D, H, I demonstrated in recorded runs | ⚠️ **Partly.** B, C (confirm + decline), D, H, I: 6/6 recorded runs pass through the real brain (`VoiceService` → `TaskRunner`, typed command over IPC) and the real VoxOS face (`--face-only --face-record`), scripted user answering through the cards' code path, **fake target app, scripted planner**; frames are rendered from the live face, not screen captures. A: every onboarding step renders and passes the a11y audit; **no fresh-user run yet**. No screen recording of any flow. | [PHASE_4_flows/](PHASE_4_flows/) (journal + frames per flow), `make flows`, [PHASE_4_face/onboarding_*.png](PHASE_4_face/) |
| Overlays never steal focus (test) | ✅ Unit test: Pulse, target preview, voice bar, Mission Control and a confirm card all on screen: none key or main, all non-activating, click-through ones ignore the mouse, app not activated, frontmost unchanged. Real app (`--face-selftest`) 3/3 runs with the IDE in front: frontmost unchanged, no activation, no key window | `OverlayFocusTests`, [PHASE_4_face_selftest.json](PHASE_4_face_selftest.json) |
| 60 fps Pulse animation, < 2 % CPU idle | ✅ Pulse animation changes on **every** display frame: 119.8–120.1 fps on this 120 Hz display (≥ 60). Idle CPU with the Pulse breathing: **0.01 %** of one core over 15 s | [PHASE_4_face_selftest.json](PHASE_4_face_selftest.json) |
| Accessibility audit of VoxOS's own UI passes | ✅ for labels: 21 surfaces (6 Console sections, 7 onboarding steps, Mission Control + pill + handoff, voice bar, 4 trust cards), **74 interactive elements, 0 findings**, read through the real AX API. Contrast ≥ 4.5:1 for every text/surface pair (test). Reduce Motion: no running animation in any Pulse state (test). Never colour alone: glyph + word for every state. ⚠️ Keyboard focusability **not judged**: Keyboard navigation is off on this Mac (macOS then gives no button focus at all). | [PHASE_4_a11y_audit.json](PHASE_4_a11y_audit.json), `ThemeTests`, `ReduceMotionTests` |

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

## Recorded flows (fake target, scripted planner, real brain + real face)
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
| Tests | brain 317 passed (+17 opt-in skipped), runner 40, Swift all suites (VoxFace 27) | `make check` exit 0 |

## Honest caveats
- One early `--face-selftest` run (before activation was measured per phase) recorded VoxOS becoming active during
  the idle phase, before any interactive overlay was shown. After adding a 2 s nothing-on-screen phase and
  per-phase activation tracking, 3/3 runs showed no activation at all. The cause of the single event is not known.
- The screen was locked while the S9 self-test and the flow recordings ran (perception saw 0 eligible elements on
  the bench), which is why the flows use a fake target.
- Keys typed in the app are stored with the app's Keychain access list; the brain reads them with `security`,
  which may ask the user once (S1 design, unchanged).

## To close the gate (needs the user at an unlocked Mac)
1. Screen-record flows B, C, D, H, I on the bench (`make run`, then type or say the commands) and flow A on a fresh
   user account; check the overlays on a second display and in a full-screen app (F58).
2. Turn on System Settings › Keyboard › Keyboard navigation and run `make a11y-audit` (judges focusability).
3. A VoiceOver pass over the cards and the Console.
