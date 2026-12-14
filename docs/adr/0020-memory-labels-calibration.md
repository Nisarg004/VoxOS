# ADR-0020: Memory and learning v1 (Phase 8a) — memory store learned from confirmed choices, decision log v2 with the executed option, hindsight labels, bench label collection, calibration chosen by cross-validation and never installed directly

**Context.** PRD §9.1–9.3 (decision log, level 1 learning incl. "memory updates from confirmed choices ('Rahul'
→ contact X after the user picked it twice)", level 2: hindsight labels, calibration first, fine-tune, shadow,
promotion gate, rollback), §5.5 (entity matching against memory in the normalizer), §11.2 (Console > Memory),
§12 Phase 8 gate ("calibration measurably improves the reliability curve (report ECE before/after); one
end-to-end fine-tune → shadow → promote cycle completes on bench data without lowering any suite metric").
Phase 8 is split (user decision, S17): **8a** (this ADR) and **8b** (S18: fine-tune, shadow, promotion, rollback,
the gate; ~$1.8 of credit approved for two `safety` runs). Later sessions shift by one.

**Decisions.**
1. **Decision log v2** (`learning/decision_log.py`, schema 2, migrated in place): `executed` (the option the step
   acted on: the planner's target or the user's pick) and `source` (`live` | `bench`). Found in S17: v1 rows say
   whether the step passed but not which option it acted on, and the gate acts on the planner's target even when
   Laya picked another, so a v1 "pass" is not a label for Laya's pick (792 of 1,578 legacy decision points are
   unusable for this reason; they are counted, not guessed).
2. **Hindsight labels** (`learning/hindsight.py`), per decision point (task, step, question, option set; every
   model's row, shadow rows included, gets the same label): **user** pick > **outcome** (executed + passed) >
   **hindsight** (failed, and a later point of the same task and question was labelled by user/outcome with an
   option this one offered, by id or else by label text). A failure alone labels nothing.
3. **Bench labels** (`learning/bench_labels.BenchLabeller`, scripted executor with `VOXOS_EVAL_DECISIONS=1`):
   before each targeted scripted step, the same question the gate asks (`DecisionGate.decide`, risk low, no
   second opinion, so no cloud call) is put to Laya on the live screen, logged `source = bench`, and the step's
   verified outcome is recorded with `executed` = the scripted target. The plan runs exactly as scripted.
4. **Calibration job** (`learning/calibration.py`, `python -m voxos_brain learn labels|calibrate`): labels →
   Laya records (log-probabilities, one-hot gold). Split **by command** (all runs of one case on one side): 30 %
   test that nothing is fitted or chosen on; the method (`none`, `temperature` = `laya.fit_temperature_map`,
   `binning` = `laya.fit_binning_map`) is chosen by **5-fold cross-validation over commands** (pooled
   out-of-fold ECE: a single 27-decision validation slice was tried first and was too noisy to choose), refitted
   on all non-test data, and scored on test with a 1,000-sample **bootstrap over test commands** for the ECE
   change. Laya's own per-bucket fitter needs ≥ 2,000 records per bucket (`MIN_BUCKET_N`), so only the
   type-level temperature is fitted at our data sizes.
5. **Nothing is installed by 8a.** A calibration result is a *candidate* (`<support>/learning/calibration/`,
   0600). Installing it, a fine-tuned checkpoint, or a changed question wording goes through 8b's shadow mode
   and promotion gate. The §5.4 thresholds are reported against the curves, never changed here (CLAUDE.md:
   tuned only by evals).
6. **Memory store** (`memory/entities.py`, `<support>/memory.db`, 0600): entities (contact / client / app /
   other, aliases, attributes) and phrases with pick counts. **Learning:** when the planner asked and the user
   picked, the longest run of command words shared by the chosen option and another option ("Rahul" in "Rahul
   Mehta" / "Rahul Shah") counts one pick, only if the pick is a fuller, name-shaped form of that phrase
   (capitalised continuation; Devanagari allowed): "Save" vs "Save as draft" teaches nothing. A phrase is
   **learned** at 2 picks with more picks than any other entity (a tie is never learned); a `memory_learned`
   audit record is written. **Matching** (in the task loop, before planning): exact names, aliases, learned
   phrases, Devanagari via the normalizer's transliteration, close spellings (difflib ≥ 0.88, same word count
   only); a phrase fitting two entities equally is reported as ambiguous ("ask which one"), never guessed. The
   planner gets a `<memory>` section; it passes the prompt Vault, so attributes like emails leave the Mac only
   as placeholders. A memory failure never stops a task.
7. **Console > Memory** (`memory.query` / `memory.forget` → `memory.result`): learned phrases (with pick counts)
   and entities, each with **Forget** (secure delete + VACUUM + WAL truncate; refused while a task runs).
   Privacy & data lists Memory and calibration results; "Delete all local data" empties both.

**Measured in S17 (bench, see PHASE_8.md).** 228 bench labels (core_actions 96/96 + web_actions 60/60 still
passed with the labeller on). Laya picked the scripted target in 131/228 (57 %); at stated confidence ≥ 0.90 it
was right 74 % of the time on test commands. **No recalibration measurably improved held-out ECE yet**
(cross-validation chose temperature, test ECE 0.195 → 0.195, bootstrap 95 % interval of the change −0.136 to
+0.118). 13 of 30 confident misses picked the bench's sidebar row "Step": the gate's state text starts its
second line with "Step:". Re-asking the 228 questions offline with `Command: … / Now: …` instead of
`Task: … / Step: …` raised accuracy 128 → 140; this is a candidate change for 8b's shadow path, not applied.

**Alternatives considered.** Backfilling `executed` for v1 rows from the gate verdict (wrong whenever the gate
asked the second opinion or the user). Choosing the method on the test slice (it would have picked binning,
test ECE 0.087: selection on test, not reported as a result). Fine-grained synthetic bench questions ("which
element is called X?" for every visible element): trivially easy, unlike real decisions. An embedding model for
fuzzy entity matching (PRD §3.2 lists embeddings; deferred in ADR-0007; difflib suffices for names).

**Consequences.** Gate part 1 (calibration measurably improves the curve) is **not met in 8a**; 8b brings live
labels from the two `safety` agent runs (decision log v2 now records them) and re-runs the job. The safety
gate's reliance on planner agreement and the second opinion is supported by the measurement (Laya alone is not
reliable at its stated confidence).
