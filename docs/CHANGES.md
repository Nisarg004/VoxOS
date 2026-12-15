# Changes

User-facing changes per session, newest first, with measured before/after numbers. Details are in
[sessions/SESSION_LOG.md](sessions/SESSION_LOG.md), decisions in [adr/](adr/README.md).

## Phase 11 — Fast path (S19–S22)
Goal: untaught, low-risk commands done in about 1–2.5 s from the final transcript, with no loss in safety or
accuracy. Plan: [PLAN.md](PLAN.md) (S19–S22), PRD §12 Phase 11 addendum, ADR-0022.

### Baseline (2026-12-15, before Phase 11)
| Command | App | Result | Time | Cost |
|---|---|---|---|---|
| "25 times 4 karo" | Calculator | done, display 100 (checked independently) | ~37 s (3 plan calls 21.7 s, 4 second-opinion calls 6.8 s, two 4 s verify timeouts) | $0.065 |
| "Kal ke liye reminder add karo: VoxOS test" | Reminders | **reported done, nothing saved** (false done) | ~29 s | $0.073 |

### S19 (11a) — measured, less waiting, safer (in progress: final re-run pending)
- **Safer:** a step that carries out a risky command is now confirmed even when its button has a different name
  (found live: "Make a copy" ran unconfirmed under a "duplicate = high" policy). VoxOS no longer says "done" while
  a failed step still fails (the Reminders false done). An emptied text field is recognised as empty.
- **Faster, a little:** background shadow checks, second opinion in parallel on risky steps, shorter wait when a
  click changes nothing, warm connections. Bench command → result p50 5.45 s → 5.34 s; done-gate p95
  2.0 s → 0.4 s. Calculator unchanged at ~30 s: the planner calls dominate (next: Tier 0, S20).
- **New measurements:** `latency` and `real_apps` suites; `voxos-eval compare` shows latency before/after.
