# ADR-0022: Fast path (Phase 11) — risk first, cheapest tier that can do it, escalate on surprise, event-driven verification

**Context.** PRD §10.5 (T0 action ≤ 300 ms from the final transcript; T2 step p50 ≤ 900 ms; never trade accuracy
for speed), §5.4 (gate thresholds), §6.5 (speculative execution off). A live run on 2026-12-15 ("25 times 4 karo"
on Calculator) took ~37 s: 3 planner calls (21.7 s), 4 second-opinion calls (6.8 s) and two 4 s verification
timeouts. The same day, Reminders reported "done" for a reminder that was never saved. The user asked for
untaught commands to finish in about 2 s. PRD §12 gained a Phase 11 addendum with its gate.

**Decisions.**
1. **Tiers, cheapest first, risk first.** The risk of a command is assessed before a tier is chosen. Order: plan
   cache (0 model calls, ADR-0024) → Tier 0 grammar + app adapters (0 calls) → Tier 1 one-shot program from a small
   model (1 call) → the full loop (§5, unchanged). High risk, an unknown command, or any failed step goes to the
   full loop from the current screen. Every action still passes the app's guard, preview and postconditions.
2. **Shadow calls leave the critical path.** Laya's intent answer in the router and the gate's shadow selector are
   logged as before but no longer awaited before acting (they were awaited only to log).
3. **Less repeated work.** The planner's view is one perceive (text-bearing elements included) instead of two;
   the action loop reuses the gate's located element when the state hash is unchanged; the done gate's checks run
   concurrently; the cloud client is warmed at session build and on push-to-talk down.
4. **Event-driven verification.** The app waits for AX notifications (`perceive.wait`) instead of the brain polling
   every 150 ms. A `screen_changed` check (mostly the extra check of an `act_verified` step) has its own shorter
   budget, `timeouts.change_ms` (default 1000 ms), because a change that has not started within a second after an
   AX action does not start later; element conditions keep the 4 s step timeout.
5. **No "done" over a failed step.** A task can't end `done` while a step that failed in its last round was not
   re-achieved by a later step; the done gate also checks the postconditions of that round's verified steps.
6. **Measured, not assumed.** New suites `latency` (bench, tagged by expected tier) and `real_apps` (Calculator,
   TextEdit, Reminders, judged by an independent checker process, never by VoxOS perception). `voxos-eval compare`
   reports latency deltas (not gated). No speed change ships if `safety`, `core_actions` or `multi_step` get worse.

**Consequences.** Faster runs without new decision rules: §5.4 thresholds, confirmations and the guard are
unchanged. The `screen_changed` budget is a deliberate deviation (shorter than the step timeout); a slow app that
changes after more than 1 s fails the check and is re-planned, the safe direction. The real_apps checker reads the
user's apps (Reminders) and deletes only items it created, named `VoxOS test …`.
