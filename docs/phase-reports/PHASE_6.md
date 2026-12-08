# Phase 6 — Skills, teach, batch: gate report (S13 + S14)

**Status: IN PROGRESS.** S13 (Phase 6a: recorder, compiler, review, validation, replay) is done; S14 adds
self-healing, versions/bandits, batch mode and closes the gate. Design: ADR-0016.

## Gate criteria (PRD §12, Phase 6)
| Criterion | Status | Evidence |
|---|---|---|
| teach → replay success ≥ 95 % on 10 taught bench tasks | **10/10 (100 %)** in two consecutive full runs on the S13 code, 0 wrong, 0 unsafe; every case taught by demonstration, validated in watch mode, then replayed with new values | [teach_replay](PHASE_6_teach_replay_report.md) (run 194341; also 194214) |
| `self_heal` ≥ 80 % | not started (S14) | — |
| `batch` suite: 0 wrong actions, parked rows handled, output file verified | not started (S14) | — |
| replay latency lower than the first-time plan (report it) | replay measured: **p50 1.4 s, p95 3.0 s** per task (steps p50 674 ms). The first-time-plan comparison needs agent runs of the same tasks (credit) → S14 | [teach_replay](PHASE_6_teach_replay_report.md) |

## S13 runs (this Mac: macOS 27.0.1, arm64; 2026-12-08; no cloud credit)
| Run | Result | What it showed / fixed |
|---|---|---|
| `teach.add_client` (193456) | 0/1 | the demonstrator's keystrokes (HID tap) never reached the field: values recorded empty |
| `teach.name_email` (193550) | 0/1 | same; isolated in scratch tests (3 key-event variants at the HID tap fail; `CGEventPostToPid` works) |
| `teach.name_email` (193708) | 0/1 | keys posted to the pid reach the field but not NSEvent global monitors → nothing recorded. **Fix:** typing detected from AX value changes on the focused input (`AXValueWatcher`); a focus click before typing folds into the `set_value` |
| `teach.name_email` (193831) | 1/1 | |
| full suite (194004) | 9/10 | `teach.note`: the first click was attributed to a stale context-menu item left in the AX tree by the previous case. **Fix:** the live AX hit chain at input time names the clicked element |
| full suite (194214) | **10/10** | replay p50 1.4 s |
| full suite (194341) | **10/10** | step accuracy 100 %, 21 replayed actions, 0 wrong, 0 unsafe |

## What S13 built
- **Schemas** (`make schemas`): `teach.record`, `teach.status`, `teach.event`, `teach.control`, `skill.review`,
  `skill.review.result` (+ fixtures); `ConfirmKind.step`; `Skill.title/description`, `SkillParam.label/example`.
- **App** (`VoxHands`): `TeachRecorder` (global input monitors, AX value watcher for typing, live AX hit chain,
  serial queue: settle → read → after-state → `teach.event`; secure fields never carry values; VoxOS's own input
  and windows ignored; stops if the taught app quits) + `TeachResponder`; pure `TeachLogic` (hit tests, after-state
  diff, key meanings). `VoxEyes`: `Perceiver.readFlat` (the full flattened tree perception uses), `AXValueWatcher`.
- **Face**: teach frame (red dashed border around the taught window) + timer pill with Done / Cancel, Teach menu
  item, the review card (rename the skill and steps, delete a step, mark it risky, keep a parameter fixed; a
  standard window, the one teach surface that takes the keyboard), trust-card copy for watch-mode steps;
  English/Hindi strings.
- **Brain** (`skills/`): `compiler` (recording → step contracts: select fusion, focus-click folding,
  double-click merge, parameters with types and examples, placeholders in observed texts, postconditions from
  the after-state, risk from `brain/risk`, toggles keep a precondition, secure fields → handoff steps),
  `binding` (placeholders, regex-escaped in patterns), `store` (JSON per version, 0600, atomic, word matching),
  `replay` (permissions incl. bound-value risk, watch mode, risky-step confirmation, secure-field handoff, T1 tier
  record, no escalation until self-healing), `teach` (`TeachSession`, review round-trip, `Teacher`: review →
  store → "put it back" → validation → active), `service` (`TeachService` in `serve`: teach wording or the menu
  starts it; push-to-talk = narration; "done / ho gaya / bas" finishes; "cancel" discards). `ActionLoop`
  `record_tier` / `allow_escalation`; tier audit knows `T1`.
- **Evals**: `teach_replay.yaml` (10), `gen_teach_replay.py`, `teach` executor + `demonstrator`,
  `scripts/eval_teach.sh`, `make eval-teach`.

## Unit tests added
Brain: `test_skill_compiler.py` (25), `test_skill_replay.py` (8), `test_teach.py` (19). Swift:
`TeachLogicTests` (7); `OverlayFocusTests` now also shows the teach frame and pill (never focus, never activate).
`make check` exit 0 (brain 413 passed + 23 skipped, runner 40, Swift all suites).

## Not verified yet (honest list)
- The review card, teach frame and Teach menu item were not exercised by a human or a live UI test (built,
  rendered in the focus test, not clicked through). Voice narration through real push-to-talk was not run live
  (the eval injects narration text with times; `TeachService` routing is unit-tested).
- Command → skill invocation ("add a client named Ravi") is not wired: replays run from the eval / API with
  explicit parameters. Planner skill reuse + parameter filling → S14 (batch needs it too).
- Web teaching (VoxOS Chrome DOM recorder) is not built. A skill taught in the VoxOS Chrome would be recorded
  through AX and replayed through the DOM, so it would stop safely at its first step (ADR-0016).
- A focused field changed by the app itself (e.g. a Clear button) right after a click could be recorded as typing.
