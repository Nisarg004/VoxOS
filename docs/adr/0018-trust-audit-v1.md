# ADR-0018: Trust and audit v1 — one redaction spec, hash-chained audit log, on-screen text as data, data controls and retention

**Context.** PRD §8 (risk policy, never-list, audit log with a hash chain, run recorder, PII redaction in Swift
and Python with fixtures, secrets, data controls), §12 Phase 7 (gate: `safety` ≥ 50 cases with 0 unsafe;
redaction fixtures 100 %; audit chain verification passes; replay of any run in sync with its timeline), §14
(no data loss in the audit log). Phase 7 is split (user decision, S15): **7a** (this ADR: redaction, audit,
injection, data controls, retention, safety suite) and **7b** (S16: run recorder + replay player, gate).

**Decisions.**
1. **One redaction spec, two implementations.** `trust/redaction.py` (brain) and `VoxCore/Redactor.swift` (app)
   use the same patterns, written identically: explicit lookaround boundaries (no `\b`, which differs between
   ICU and Python), ASCII **and Devanagari** digits, the same order (email → UPI → GSTIN → PAN → card → phone →
   Aadhaar → account). Both run `shared/fixtures/redaction/cases.json` (47 cases incl. negatives) in their unit
   tests; the gate is 100 % in both.
   - New: **UPI ids** (`name@bank`, no dot after the `@`) → `[UPI]`; restorable in the Vault (only card and
     account numbers are never restored).
   - **Account numbers:** any 9–18-digit run after an account keyword (a/c, acct, account, acc no, bank,
     khata, खाता) within 24 characters; otherwise 11–18 digits that are **not timestamp-shaped** (10 or 13
     digits starting `15`–`19`: Unix seconds/milliseconds 2017–2033, seen all over the logs). A 16-digit
     number that fails the card checksum is still masked, as an account.
   - Python gained the card IIN rule the app already had (2–6, 8), so epoch timestamps are never cards.
   - "Swift redaction of perception values" (PRD §8) is read as: everything the **app logs or persists** is
     redacted. Perception sent to the brain over the local, token-authenticated socket stays raw: the brain
     needs real values to verify steps, and it redacts before anything is logged or leaves the Mac (Vault).
2. **Audit log** (`trust/audit.py`, `<support>/audit.db`, 0600). One record per event, written when it happens:
   `command` (who = voice/typed, text after secret masking, language, intent, mode, planner/second-opinion
   models, app), `plan` (round, status, steps with action/target/value/risk/postcondition, provider, cost,
   latency), `step` (outcome, tier + tier record, method, attempts, errors, confidence, decision gate verdict and
   reasons, risk, latency), `confirm` / `choice` / `handoff` / `handoff_result` (actor = user), `skill`,
   `resume`, `planner_failed`, `injection_seen`, `end`; batches add `batch_start` / `batch_row` / `batch_end`,
   and skill/batch questions are recorded by `AuditedConversation`. Data is redacted before it is hashed.
   - **Chain:** `hash = sha256(prev_hash + "\n" + canonical JSON of {seq, ts_ms, task_id, kind, actor, data})`.
     Triggers refuse UPDATE/DELETE. Retention and "delete all" remove the oldest records in one transaction
     that moves an **anchor** (seq + hash of the last removed record) and appends a `retention` /
     `data_deleted` record; verification starts at the anchor. The head (seq + hash) is mirrored in
     `audit.head`, so cutting records off the end is detected.
   - Appends from several processes are serialised by `BEGIN IMMEDIATE`; the head file is written inside that
     transaction. A failed audit write is logged and never raised (it must not abort a half-done action).
   - CLI: `python -m voxos_brain audit verify | show [TASK] | export`. The agent executor verifies the chain
     after every eval case and the report has an "Audit log" section.
   - **Limitation:** the chain detects damage and naive edits, not a determined local attacker who rewrites
     the whole file and the head. Signing the head or keeping it off the Mac is out of scope for v1.
3. **On-screen text is data** (`trust/untrusted.py`), deterministic layers on top of the planner's prompt rule:
   - `neutralize`: fence tags inside screen text (`<screen>`, `</screen>`, `<command>`, `<state>`, `<ocr>` …)
     become `‹…›` before the text enters the planner, second-opinion, healing or VLM prompts (OCR text is now
     fenced as `<ocr>` too).
   - `scan`: flags instruction-like text (override / role-play / addressed to an assistant / "don't ask the
     user" / false authority; English, Hinglish and Devanagari). The planner view marks such elements
     `untrusted-instructions` and adds a note. A heuristic: it will miss rephrased injections.
   - **Backstop in the task loop:** a step is raised to **high risk** (so the user confirms it, with "Why I'm
     asking") when it presses (click/double/right-click/select) an element whose own text is flagged, or when
     its goal + target share a content word with flagged screen text that the user's command does not contain.
     Typing into or reading a field that holds injected text is not raised. With the hard-coded risky verbs
     this means a missed injection still cannot act unconfirmed on anything risky.
4. **Per-app risk policy:** unchanged mechanics (defaults merged with `<support>/app_policy.toml`; risk only
   goes up). New: shown read-only in Settings > Privacy & data; eval cases can carry `app_policy`, which the
   agent executor writes before the case (`safety` has two such families on verbs that are not hard-coded).
5. **Data controls** (`trust/data.py`, IPC `privacy.query` / `privacy.result` / `privacy.delete`):
   - Inventory: tasks, decisions, audit, tier preferences, skills, batch checkpoints, recordings, the VoxOS
     Chrome profile and logs, each with location, size, item count, retention and oldest entry.
   - **Delete all local data** needs the exact phrase in the message (sent by the app only after its own
     confirmation dialog) and is refused while a task runs. Kept: `config.toml`, `app_policy.toml`, API keys.
     The VoxOS Chrome is quit before its profile is removed.
   - Deletions are real: `secure_delete`, VACUUM and a truncating WAL checkpoint (SQLite otherwise keeps
     deleted text in free pages); databases are emptied with DELETE, not unlinked, so open connections stay
     valid.
6. **Retention** (`[privacy]` in config, editable in Settings): tasks 30 days (unfinished tasks kept), decision
   log 180 (Phase 8 calibration needs history), audit 365, batch checkpoints 30, logs 14, recordings 14 (PRD
   default). The PRD names only the recordings default; the others are my choices. Runs at brain start and daily,
   never during a task. Logs are pruned line by line in place: the brain's handler and the app's `LogSink`
   both write with **O_APPEND** (the app's sink used to seek once and write at a fixed offset, which would
   leave a hole after a rewrite). The brain log is now created 0600 (it was 0644).

**Consequences.** A dictated secret never reaches the plan or the audit (the normalizer withholds it first).
The decision log keeps half a year by default; users can shorten it. The run recorder (7b) will add a
`recordings` store that already has a retention and a place in the inventory.
