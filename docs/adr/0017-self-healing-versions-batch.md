# ADR-0017: Skills v2 — self-healing by proposer + decision models, Thompson-sampled versions, command → skill, batch mode from files

**Context.** PRD §7.3 (re-location by fingerprint; if not found: prune → Laya picks → act with extra
verification → new version with `healed_from`; bandit among active versions; suspension after 3 consecutive
failures), §7.4 (batch: CSV/XLSX read directly, mapping preview, per-row checkpoints, parking, new XLSX, summary),
§10.2 (`self_heal` ≥ 15 cases, `batch` ≥ 5 files), Phase 6 gate. Builds on ADR-0016. ADR-0007: no embeddings.

**Decisions.**
1. **Healing = a deterministic proposer confirmed by two models** (`skills/heal.py`). The PRD says "Laya picks
   the best match". **Deviation (measured in S14):** in the self_heal runs Laya picked the wrong element in 8 of
   8 disagreements with the second opinion (e.g. "Client" for "Sort by client", an unnamed button for "Save",
   "Step" for "Clients"), so healing's first opinion is the **planner model** through `LLMSelector`
   (`Healer.for_models`) and Laya runs in **shadow** (asked and logged, never acted on) until calibration (as
   ADR-0008 did for intent/risk). The rules:
   - the **proposer** scores same-role candidates that have readable text (an old button never becomes a text
     field; nameless elements are not offered) by visible-text similarity to the old title/label (mean of word
     Jaccard and containment, plurals folded) and neighbour-word overlap; the stale identifier and path are
     ignored. It proposes only with score ≥ 0.4 and a lead ≥ 0.15;
   - the **selector** chooses among those candidates **plus "none of these does the same job"**; the question
     says the app may have been updated and asks which element *does the same job now*;
   - proposer = selector with p ≥ `act_verified_p` on a low-risk step → heal (the LLM selector reports no
     probability, so in the product this path never fires and every heal needs the second opinion);
     otherwise the **second opinion** (Jev Router) must agree — with the proposer when there is a proposal, else
     with the real element the selector ranks highest; otherwise **ask the user** (flow G: the models' picks +
     "none: stop"), or stop safely. Every healing question goes to the decision log (`purpose: heal`, tier T1).
   - A healed step always runs with extra verification (`extra_check`). Its **risk is re-assessed on the new
     element's words** ("Save" healed to "Submit form" is high risk): a high-risk or newly riskier step is
     confirmed by the user with the new target named (picking an element is not consent to a risky action),
     and the healed version keeps the higher risk and allowance. (S14 found this live: before the fix the
     healing run clicked "Submit form" at the old step's low risk.)
2. **Replay with healing** (`SkillReplayer(healer=…)`): before each targeted step the fingerprint is re-located
   (T1, waiting up to the step timeout); only if that fails does healing run (tier record `T1` → `T2`, the
   audit ladder for T1 becomes `T1, T2`). The healed fingerprint replaces the old one **everywhere** in the
   skill (later targets, preconditions, postconditions), keyed by the old fingerprint. A postcondition that fails
   after the action was performed, because the element it checks was renamed, is healed the same way (never by
   asking) and checked again; a check that also names the element's text gets the healed element's text. Replays no longer repeat a performed action whose check failed
   (`retry_unverified=False`, as in the task loop): a second click undoes a toggle.
3. **Healed fingerprints keep placeholders**: values of the replay are turned back into `{param}` placeholders
   before a healed version is stored ("Saved: Ravi" → "Saved: {name}"), and are rich enough to heal again
   (identifier when present, role, title/label, three neighbours, path). The compiler now keeps an appeared
   element's text in its check (fingerprint title **and** `title_contains`), so (a) it can be healed when its
   identifier changes and (b) in a batch, row 2's "Saved: …" check can't pass on row 1's summary.
4. **Versions** (`skills/versions.py`): a fully verified healed replay saves v(N+1) (`active`, `healed_from`,
   `stats.last_healed`), deduplicated if the same heal already exists. That run counts as a **failure** of the
   version that ran and the first success of the healed one. **Thompson sampling** (Beta(successes+1,
   failures+1)) picks among active versions per run; **3 consecutive failures suspend** a version (kept on disk);
   **rollback** re-activates a version and retires newer ones (`voxos_brain skills --rollback SLUG N`). A user
   stop or a declined question is neither success nor failure.
5. **Command → skill** (`skills/invoke.py`, in `TaskRunner.run` before planning): active skills of the task's
   app whose title words are all in the command (≥ `thresholds.skill_reuse_similarity` = 0.85, existing config
   key); the planner model fills the parameters from the command through the PII `Vault` (strict JSON
   `FillReply`: `uses_skill` + one value or null per parameter). A value is accepted only if it is in the
   command, has the parameter's type and isn't a card/account number; anything missing, rejected, or
   `uses_skill: false` → plan as usual (nothing guessed). Word matching is loose ("add a note for the client"
   matches "Add a client"); `uses_skill` is the guard. A skill run has no checkpoint: a stopped skill run ends
   as cancelled, not paused.
6. **Batch** (`skills/batch.py`, CLI `voxos_brain batch SKILL FILE`): CSV (`csv`) / XLSX (openpyxl, first
   sheet) read directly; header = first non-empty row; blank rows before the first or after the last data row
   are skipped, a blank row between data rows is a row (parked: "no <field>"); ≤ 1000 rows. Columns map to parameters by header words
   vs. the parameter's name/label (+ a small synonym table) and the sample values' type (an email parameter
   never takes a column of names), greedily one column each; a parameter without a column stops the batch
   before it starts. The mapping and row 1 are confirmed (`confirm.request`, new kind **`batch`**). Rows run in
   order through `SkillLibrary.run` (versions + healing); a row is **parked** for a missing/mistyped value, a
   card/account number, a value that makes the bound plan riskier than the skill allows (`ReplayRefused`), or a
   declined handoff/confirmation inside it; a user stop halts the batch with the row still pending. Each row is
   checkpointed (`<support>/batches/<id>.json`, 0600, atomic); `--resume ID` continues. Output: a **new** XLSX
   next to the input (`<name> - VoxOS results <date time>.xlsx`, never the input, never overwritten) with the
   input columns + `status`, `values`, `verified_at`, `run_id`, `notes`; then a spoken/printed summary.
7. **Evals**: bench-native gets a reset option `ax_ids: "renamed"` — every exposed AX identifier is replaced by
   an unrelated deterministic one (an app update); events and state keep the real ids. Without it, variants B/C
   keep the same identifiers and a replay would re-locate everything by identifier, so a `self_heal` score
   would mean nothing. `form_save` submit events carry the saved record (batch rows judged one by one). The
   teach executor: `teach.command` (replay from the spoken command, values must equal the case's),
   `teach.replay_on` (self_heal: replay on B/C with renamed ids, then a second bandit-chosen run is judged; the
   healing run's events are judged for wrong/unsafe actions via `prior_events`), `teach.batch` (write the file,
   confirm the mapping, run, check the output file's statuses and that the input is unchanged). New assertion:
   `event` + `values` (the values of matching events, in order). A bench reset closes any open menu (a context
   menu left open by a failed case took the next case's first click), and when a demonstration fails its
   events are the simulated user's, not VoxOS's.

**Consequences.** Healing costs a second-opinion call (Jev) per disagreement or medium/high-risk step, and a
failed T1 re-location waits the step timeout first. Batch is started from the CLI only: no file picker,
no voice route ("batch" intent still answers that it can't start by voice), no Mission Control row progress, no
"Open file / Replay" buttons, and parked rows are not in the console's "Needs you" inbox (its Resume would
re-plan the row's text) — they are in the checkpoint, the output file and the summary. Web skills (DOM recorder)
are still not built (ADR-0016).
