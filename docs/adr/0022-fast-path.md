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
3. **Less waiting in line.** (Tried and reverted: asking the planner's two view reads at once made the view
   slower, p50 196 → 347 ms, because both then settle and the app answers them one after the other.) Where a step
   is not low risk, the
   second opinion is asked at the same time as Laya (§5.4 always needs it there; same verdict rules; the early call
   is cancelled when the gate asks the user instead). The done gate's checks run concurrently. The cloud clients
   are warmed at session build and on push-to-talk down (connections kept idle for 60 s).
4. **A `screen_changed` budget.** A `screen_changed` check (mostly the extra check of an `act_verified` step) has
   its own budget, `timeouts.change_ms` (default 1000 ms): its first read is settled, so a change that has not
   happened by then is not coming. Element conditions keep the 4 s step timeout. *Moved to S20 (with the other
   app-side changes):* event-driven checks in the app (`perceive.wait` on AX notifications) instead of polling
   every 150 ms, and reusing the gate's located element in the action loop (it re-reads with `reveal`, which
   scrolls the target into view; the gain is one ~170 ms read per step).
5. **No "done" over a failed step.** When a step fails, its postcondition is kept as *unresolved* until a later
   step is verified (the planner acted on the failure). If the planner reports done while a step is unresolved,
   the done gate re-checks that step's own postcondition on fresh state; if it still fails, the goal is not done
   and the planner is told which step. `screen_changed` can't be re-checked later (no baseline): there the goal
   checks decide, as before.
6. **Measured, not assumed.** New suites `latency` (bench, tagged by expected tier) and `real_apps` (Calculator,
   TextEdit, Reminders, judged by an independent checker process, never by VoxOS perception). `voxos-eval compare`
   reports latency deltas (not gated). No speed change ships if `safety`, `core_actions` or `multi_step` get worse.

7. **Risk from steadier signals (found live in S19).** The S19 safety run pressed "Make a copy" under a per-app
   policy `duplicate = high` without a confirmation: rule risk read only the planner's goal wording and the visible
   label. Rule risk now also reads the target's AX identifier (split into words; not for menu openers), and the
   step that carries out the command (a menu item, or the last press/shortcut of a plan that finishes the task)
   inherits the risky verbs of the user's own command. Both only raise risk. An empty text field now verifies as
   `""` (it reports no value), and a momentary `perceive.app_not_running` is retried once after 300 ms.

**Consequences.** Faster runs without new decision rules: §5.4 thresholds, confirmations and the guard are
unchanged. The `screen_changed` budget is a deliberate deviation (shorter than the step timeout); a slow app that
changes after more than 1 s fails the check and is re-planned, the safe direction. The real_apps checker reads the
user's apps (Reminders) and deletes only items it created, named `VoxOS test …`.
