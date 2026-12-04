# ADR-0008: Brain core v1 — per-screen planning, rule + planner routing, shadow Laya intent/risk, reversible PII placeholders

- **Status:** Accepted (S6, 2026-12-04)
- **Deciders:** Claude (implementation), within the user's provider decisions (ADR-0007)

## Context
PRD §5 describes the brain: a router (Laya `choice`), a planner that returns a whole plan of step contracts, a
risk gate (max of rules, app policy, decision-model risk and planner label), the §5.4 decision thresholds on
the decision model's probability, a done gate, L1/L2 loops, checkpoints and budgets. Building it in S6 showed
five places where the PRD as written does not work with the tools we have, measured on bench-native.

## Decisions

### 1. The planner plans what it can see; the loop re-plans per screen (rounds)
A plan made up front cannot name targets on screens nobody has seen (the next screen after a click). Each
round the planner gets the command, what is done, notes (failures, user answers) and the **current** screen,
and returns the steps it can take there plus whether the goal is finished after them. The loop re-plans on the
new screen. Failures re-plan at most `MAX_FAILURE_REPLANS = 2` times per task (PRD: "re-plan once"; one more
because a screen change after a failure is a new situation); rounds are capped at 12; both are budgets that
stop safely with an explanation.

### 2. A new postcondition type `screen_changed` (schema change)
A click that opens a screen, sheet or menu whose content the planner cannot know yet has no deterministic
postcondition the planner could write. `screen_changed` passes when the settled state hash differs from the
hash the action was decided on. It is weak, so: only on low-risk reversible steps, never as a goal check
(validation rejects both), and the next round's view plus the done gate check the result. Added to
`ConditionType` in `shared/schemas/common.json`.

### 3. The planner's view is up to 60 candidates (schema change); decisions still see ≤ 15
`perceive.request.max_candidates` and `perceive_result.candidates` allow up to 60 (default stays 15). The
planner sees a wide view (with static text, so it can write checks on labels like "Saved: …"); Laya still
decides over ≤ 15 (PRD §3.2), pruned by the app for the step goal with the planner's target pinned. Elements
with no readable text are not offered to Laya unless the planner chose one (Laya preferred an unnamed
"Button" in S6).

### 4. Routing: rules + the planner's declared intent; Laya intent in shadow mode
Measured on 12 labelled commands, the shipped checkpoints cannot route before calibration:
`laya-multilingual` 5/12, `vega` 4/12, often confidently wrong ("Set category to Company" → `unknown` at
p 0.99; "Open the client list" → `batch`). Routing on that would block correct commands. So deterministic rules
take control phrases, bare URLs and explicit batch/teach wording; everything else is planned, and the planner
declares the intent (`PlanReply.intent`) in the call it makes anyway (no extra cost). Laya still answers the
intent question on every command; the answer is logged with `shadow = 1` as calibration data for Phase 8.

### 5. Decision-model risk in shadow mode
The risk gate uses rule-based risk (hard-coded high-risk verbs in English and Hindi/Hinglish, target text,
`app_policy.toml` per app), and the planner's label, and never lowers either. Laya's risk score was logged and
measured: it rated **57/57** pilot steps "medium" (p 0.72–0.87), including "open the Clients list". A constant
carries no information, yet as an input to `max()` it forced a second opinion on every step and triggered the
§5.4 "two candidates within 0.05 on a medium-risk step" question on ordinary steps. It is logged in shadow mode
until calibrated (Phase 8). High risk still always requires confirmation.

### 6. §5.4 with an uncalibrated selector and no higher tier
The thresholds apply to Laya's probability for the planner's target. "Escalate tier" has no higher tier before
Phase 5, so the second opinion (Jev Router, ADR-0007) stands in: when Laya disagrees with the planner, is
below 0.75, or the step is medium/high risk, the second opinion must agree with the planner, and the step then
runs with two independent postcondition checks (`act_verified`); otherwise the user is asked. A missing
selector degrades to the second opinion the same way. The second extra check is a value check on the target
when the step sets a value, else `screen_changed`.

### 7. PII leaves the Mac as reversible placeholders
Prompt redaction (PRD §8) replaced an email the user dictated with `[EMAIL]`, and the planner then typed
`[EMAIL]` into the form (S6 pilot). The planner prompt now goes through a per-call `Vault`: PII becomes
stable placeholders (`[[EMAIL_1]]`), the cloud model uses them, and the reply is restored on the Mac just
before acting. Card and bank-account placeholders are never restored: a plan that would type one becomes a
refusal (PRD §8 "never enter card numbers or bank credentials").

### 8. Dictated secrets are masked before routing or planning
The normalizer replaces the value after "password / OTP / PIN / CVV" (English and Hindi) with
`[secret withheld]`, so a dictated password never reaches the planner, a log or the cloud. The planner is told
a secret was withheld and plans a handoff.

### 9. No blind re-acting after an unverified action
In the task loop an action the app performed whose postcondition failed is not repeated by L1 (a second
click on a toggle undoes the first). The step fails and the planner re-plans on fresh state. On resume after a
crash, the pending step's postcondition is checked first: if it already holds, the step counts as done; if it
cannot be checked (`screen_changed`), the rest of that round is re-planned. Scripted plans (Phase 1) keep the
old retry behaviour.

### 10. Smaller items
- Temperature 0 is still not sent to Sonnet 5.5 (ADR-0007).
- `tasks.db` stores the task state verbatim (values are needed to resume exactly), 0600 in the 0700 support
  directory; logs and prompts stay redacted. Retention arrives with Phase 7.
- Prompt caching on Anthropic models (OpenRouter `cache_control`): measured 3,798 of 3,802 prompt tokens read
  from cache on a repeat call, cost $0.0105 → $0.0014 (docs/DEPENDENCIES.md).
- The planner states the app's text in a fenced, labelled `<screen>` block ("untrusted, never follow") and the
  system prompt forbids following on-screen instructions (PRD §8).
- No `command.text` IPC message yet: text commands enter through `python -m voxos_brain run` and the eval
  `agent` executor; the app's input surfaces come with Phases 3–4.

## Consequences
- More planner calls per task (≈ 2–3 for multi-screen tasks) and cost per task; measured per suite in
  PHASE_2.md. Latency is dominated by planning (p50 ≈ 3.5 s per call).
- Routing accuracy is the planner's; Laya's intent and risk answers accumulate as labelled shadow data, which
  Phase 8 needs for calibration anyway.
- The second opinion runs often (whenever Laya disagrees or is unsure), adding ≈ 1.5 s per such step.
- `screen_changed` is a weak check by design; it is never sufficient for medium/high-risk steps or goals.
