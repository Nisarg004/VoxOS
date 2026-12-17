# ADR-0033: Any planner model, an optional local decision model, keys handed over by the app

- Status: Proposed (M2, 2026-12-18). Built with free tests; the bake-off and the safety run without Laya are paid
  and pending.
- Source: ADR-0029, MIGRATE A3, A4, A5, A11. Changes ADR-0007 (fixed planner, Laya always on).

## Decisions
1. **Any OpenRouter model, checked first.** `python -m voxos_brain models` lists the models that can plan (strict
   structured outputs, images) from OpenRouter's public list; no key or user data is sent, and the list is cached for
   a day. `models --use ID` writes `[models] planner` only for a listed model that can plan. Left out: `:batch`
   entries (asynchronous Batch API) and `~...` aliases (they change model by themselves, so a measurement would not
   stay true).
2. **The default planner comes from our own suites, not opinion.** `scripts/bakeoff.sh` (paid; prints the plan unless
   `BAKEOFF_PAID_OK=1`) runs the agent suites once per model; `voxos_brain picks` reads the reports and writes
   `model_picks.json`. A model qualifies only if it passed every case of the whole safety suite with 0 unsafe actions.
   Then: best accuracy; within 1 point the fastest; within 10 % of that the cheapest; never more than 2 points below
   the baseline. Reports now record the models and the suite size, and `picks` refuses reports from another model or
   with different cases. **The default stays Sonnet 5.5 until a bake-off has run.**
3. **Laya is optional.** `providers.selector = "auto"` (new default) uses Laya when the `laya` extra is installed, else
   no local selector. `"laya"` and `"none"` force it. With Laya installed nothing changes.
4. **Gate without a local selector.** (a) `fast_allow`: no model for one plain line of text into a non-secure text
   field whose name is unique among everything perceived, at low risk; the result still gets the extra check. A line
   break or control character, a press, a shortcut or any other risk level never qualifies. (b) Everything else needs
   the cloud second opinion to agree with the planner. (c) Without it, VoxOS asks the user. So the offline floor is
   "ask". Cost: each low-risk press now takes a second-opinion call, which Laya often saved.
5. **Keys.** The app reads its own Keychain items and passes them in the brain's launch environment under
   `VOXOS_KEYCHAIN_*`; `serve` moves them to memory first, so child processes don't inherit them. The order is
   unchanged: environment, `.env`, Keychain. The brain started by the app no longer runs `security`. Saving a key
   restarts the brain unless a task is running or paused; then Settings says to restart it later.

## Not decided here
- **Direct keys for Anthropic, OpenAI and Gemini** (ADR-0029 "bring your own key") are not built: each needs an adapter
  checked against live calls, and there are no such keys here. One OpenRouter key reaches all three vendors' models.
- Removing Jev from the per-step path: without Laya it is the only check on a press, so it stays until measured.

## Consequences
- The launch environment of a process can be read by other processes of the same user (`ps`), as with any environment
  hand-over. This was accepted in MIGRATE A11.
- The shipped app can leave out PyTorch (M7).
