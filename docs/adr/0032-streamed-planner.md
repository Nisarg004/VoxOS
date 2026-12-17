# ADR-0032: Streamed planner, first safe step started early (off until its gate passes)

- Status: Proposed (M1, 2026-12-18). Built and tested with free tests; **off by default**
  (`[flags] streamed_planner = false`) until the paid M1 gate passes (MIGRATE §6).
- Source: MIGRATE A1 (Freefall `brain/loop.py`, `stream_guard.py`: commands run as their lines arrive).

## Context
A planned command waits for the whole planner reply before anything happens (~5.5 s p50, `latency` suite).
Freefall runs each command line as soon as it is complete. VoxOS's planner answers one strict JSON object that is
validated as a whole (the 0-unsafe record depends on it), and its risk rule "a press that completes the command
carries the command's risky verbs" needs the whole plan.

## Decisions
1. **Keep the strict JSON reply; read it while it streams.** `OpenRouterLLM.stream_json` (SSE: keep-alive comment
   lines skipped, deltas from `choices[0].delta.content`, usage + cost from the final chunk, mid-stream `error`
   chunks raised; same request as `complete_json`, PII-redacted prompt, cached system prompt).
   `brain/plan_stream.ReplyStream` reports each top-level field and each `steps` element as soon as it closes (a
   character scanner aware of strings and escapes; any unexpected shape stops it).
2. **Only step 0, only when safe, starts early.** `Planner.plan(on_first_step=)` hands step 0 over when (a) step 1 has
   begun streaming (so step 0 is not the last step), (b) the reply already said `status: act` with a supported
   intent, (c) step 0 converts cleanly on this screen exactly like a full plan (ids checked, placeholders restored,
   card/account values refused). The task loop then starts it only if it is a **non-press** action (`set_value`,
   `type_text`, `focus`, `scroll`: the completes-the-command rule can't apply), the planner rated it **low risk**,
   the command was **typed** (a spoken one may first need the several-requests question), and the mode acts. The
   step goes through the normal `_run_step`: target located, risk rules, decision gate, confirmations, the app's
   guard, verification.
3. **The whole reply is still validated.** If the final plan's step 0 is the same step, `_run_steps` uses the early
   result (same audit, checkpoint and bookkeeping). If the plan is invalid, not `act`, or different, the early step
   is recorded through the same bookkeeping and the task plans again on the fresh screen (no repair of the old
   reply: the screen changed). If the planner call fails after an early step, the step is recorded and the task
   stops as it does today (never re-planned from the stale context). A step never runs twice.
4. Without an early step, nothing changes: an invalid streamed reply falls back to the plain call with its repair.
5. **A6 (warm-up)** was already built (ADR-0022: push-to-talk down warms every cloud client); **A2** (risk check
   during the stream) is folded into (2): the early step's checks run while the rest streams. **A3** (gate tiers)
   moves to M2 with the decider changes.

## Measured (free, SIMULATED model speed)
`brain/tests/test_bench_speed.py` (`VOXOS_BENCH=1`), real TaskRunner + fake app, stand-in model 1.2 s to first
token then 300 chars/s, 10 runs per mode (`benchmarks/streamed_planner.json`): first action p50 **4489 → 2806 ms**;
task done p50 **4497 → 4573 ms** (no gain: the next step waits for the end of the reply, and the fake app's steps
take no time, so nothing overlaps). Real gains on real apps and models are unmeasured: that is the paid gate.

## Consequences
- The perceived wait (first visible action) drops; total time only drops by the overlap of step 0's own work.
- Bigger total gains need the planner to emit less (shorter replies, fewer rounds) or a faster model: M2.
