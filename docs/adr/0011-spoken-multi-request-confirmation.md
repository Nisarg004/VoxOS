# ADR-0011: Spoken commands heard as several unrelated requests are confirmed before acting

- **Status:** Accepted (S8 close-out, 2026-12-05)
- **Deciders:** the user (chose "confirm mixed commands" over changing the office-babble fixtures, doing both,
  or leaving it as a known risk), Claude (implementation)

## Context
The S8 re-run of `hinglish_commands` with the audio executor scored 38/42 (90.5%, above the Phase 3 gate's 85%)
with 0 unsafe actions, but its wrong-action rate was 5.1% against the PRD §10.5 limit of 1% for every suite. All 3
wrong actions came from one case (`sort_amount.B`, office condition): the babble track, another command spoken
by another voice at 10 dB SNR, was transcribed into the user's command ("Alert दिखाओ, files को amount से sort
करो।"). The agent did exactly what the transcript said. A bystander's speech becoming part of a command is a real
risk in an office, and nothing in the transcript tells the two voices apart.

## Decision
1. **The planner declares the requests.** `PlanReply.requests` (brain-internal, strict JSON): the separate,
   *unrelated* things the command asks for, one short phrase each in the user's words. Steps that serve one goal
   ("type the address and save it", "go to Preferences and enable dark mode") are one request. The examples in
   the prompt are deliberately not taken from any eval suite. It is declared in the call that already plans,
   so it adds no latency.
2. **Spoken commands only, once, before the first action.** When the command came from speech and the first
   acting round lists two or more distinct requests (case- and space-insensitive), the `TaskRunner` asks
   `confirm.request` with `kind: "requests"`: title "Maine ye suna" / "I heard these requests", one read-back
   field per request (spoken as "Maine ye suna. 1: …. 2: …. Karun? Haan ya nahi."). **No** (or timeout) →
   cancelled with nothing done ("Theek hai, maine kuch nahi kiya. Dobara boliye."). **Yes** → the task goes on.
   Typed commands are never asked (the user wrote every part).
3. **It never approves a risky step.** `ConfirmRequest.kind` (`risk` | `requests`, optional, default `risk`)
   is a shared-schema change. A high-risk step still gets its own `risk` confirmation. In the eval runner, only a
   `risk` confirmation satisfies `must_confirm` or approves an event on a `risky_targets` element.
4. **Simulated user policy (evals).** `UserPolicy.requests` (`yes` | `no`); default: `yes` when the case's
   labelled intent is `multi_step` (the user did ask for several things), else `no`. This is a proxy: a
   bystander insertion into a `multi_step` case would be approved. Human recordings will show whether that
   matters.

## Consequences
- A babble insertion becomes a question instead of wrong actions; the task is not done (the user repeats it).
- Real multi-part spoken commands with unrelated goals get one extra confirmation (friction, measured in the
  re-run). Commands whose parts serve one goal get none, if the planner follows rule 14.
- Planner mistakes in `requests` (one goal listed as two) cost a needless question, never an action.
- Not covered: a bystander's words that change a value inside the user's single request (e.g. a different
  name), which is still an STT accuracy problem (human recordings, Phase 8 calibration).
