# ADR-0016: Skills v1 — teach recorder in the app, deterministic compiler, JSON skill store, replay through the action loop

**Context.** PRD §7.1–7.3 (skill format, teach mode, replay), §4.3 (T1 = skill replay, re-located by
fingerprint), §0.4 rule 3 (test-first for the skill compiler), Phase 6 gate (teach → replay ≥ 95 % on 10 taught
bench tasks; replay faster than a first-time plan). Self-healing, bandits and batch mode are S14 (PLAN.md).

**Decisions.**
1. **The recorder lives in the app** (`VoxEyes/TeachRecorder`), armed by `teach.record` (brain → app,
   start/stop, optional `bundle_id`; empty = the frontmost app that isn't VoxOS) and answered with
   `teach.status`. It watches input with NSEvent global monitors (Accessibility only, like `InputGuard`), ignores
   VoxOS's own synthesized events (`voxosEventMagic`) and VoxOS's own windows, and streams one `teach.event` per
   user action:
   - **Clicks** (left/double/right): the clicked element is named by a **live AX hit test taken inside the event
     handler** (the element under the pointer and its ancestors: role, identifier, title, frame), matched to the
     latest settled read by identifier, else role + frame; only if nothing matches does a geometric hit test on
     that read decide, and the target is marked `hit_checked: false` (the compiler warns). Geometry alone picked
     a stale context-menu item still in the AX tree in the first S13 run. The fingerprint is the Perceiver's
     own (`Fingerprint(candidate:)`, from `Perceiver.readFlat`), so replay re-locates it with the same `Locator`.
   - **Typing** is collapsed into one `set_value` per field. It is detected from the app's **AX value changes on
     the focused text input** (`kAXValueChangedNotification`, `AXValueWatcher`), as well as from key events; so
     paste, dictation and autocomplete count, and so does input that never passes the global monitors (S13:
     keystrokes posted to an app's pid aren't seen by NSEvent monitors). The value is read from AX when typing
     ends (another click, a special key, focus moves, stop) — before the click that ends it lands. A click into
     a field right before typing into it is folded into the `set_value`. **Secure fields never yield a value**
     (the watcher and the key path skip them, and Secure Event Input hides their keys anyway): a click into one
     becomes a `secure_focus` event.
   - **Special keys** (Return, Escape, arrows, ⌘-shortcuts) become `key_combo`; bare Tab/⇧Tab (focus moves) are
     dropped, since replay targets fields by fingerprint. Scrolls are ignored (replay reveals targets); drags are
     reported as `unsupported`.
   - After each action the app waits for the AX settle and re-reads: the event carries the **after-state**
     (target value, whether it's still there, window title, elements and texts that appeared/disappeared). That
     snapshot is also the "before" of the next action.
2. **Narration = push-to-talk utterances during teach mode** (no always-on microphone). Their transcripts and
   times go to the brain's `TeachSession`; "stop teaching" / "ho gaya" / "bas" end the recording. Narration
   labels the actions that follow it, until the next narration.
3. **Compiler** (`skills/compiler.py`, pure, test-first): recording → draft `Skill`.
   - a popup (`AXPopUpButton`/`AXComboBox`, whose value is the choice) click + menu-item click fuse into
     `select_option`; an action menu (`AXMenuButton`) stays two clicks; a click followed by a double-click on the
     same element is one double-click; typing → `set_value`; checkbox/switch clicks keep a
     **precondition** (the value before), so a replay never toggles the wrong way; `secure_focus` → a handoff
     step (the user types the secret, ADR-0006).
   - **Parameters**: every typed value and every option picked becomes a parameter, named from the field's label
     and typed by the normalizer's detectors (email, phone, date, gstin, pan, number, else string); the demo value
     is kept as `example`. Where the value shows up in later postconditions (e.g. "Saved: Kiran Rao") it is
     replaced by the placeholder too. Placeholders are `{name}` inside strings; regex patterns escape bound values.
     A parameterised **choice target** (a radio/segment "Company") keeps role + near text and its title becomes
     the placeholder (identifier and path dropped, since they name the demo's option).
   - **Postconditions from the after-state**, strongest first: target value equals (set_value, select, toggles);
     an element with an identifier that appeared → `element_exists`; a text that appeared → `element_exists`
     (title contains); the target disappeared (a dialog closed) → `element_absent`; else `screen_changed`, which
     the compiler only allows on low-risk reversible steps — otherwise the step is marked for review.
   - Risk: the existing risk policy (`brain/risk`: verbs, `app_policy.toml`) labels each step; the user can mark a
     step risky in review; `permissions.max_risk` = the highest step risk.
4. **Review card** (`skill.review` → `skill.review.result`): the app shows the draft (rename the skill, rename or
   delete steps, mark a step risky, keep a parameter fixed), save or discard. Timeout = discard.
5. **Validation run**: the saved draft (`status: validating`) is replayed once in **watch mode** with a
   `confirm.request` (new kind `step`) before every step. Only a fully verified validation run makes the skill
   `active`; otherwise it stays `validating` with the failure noted.
6. **Store**: JSON files under `<support>/skills/<slug>/v<N>.json`, validated by the generated `Skill` model,
   written atomically (0600). Versions are kept (rollback; `healed_from` arrives with self-healing). Schema
   additions: `title`, `description`, `params[].label`, `params[].example`.
7. **Replay (T1)** binds parameters, checks the skill's permissions (app, `max_risk` vs. the bound plan) and runs
   the steps through the same `ActionLoop` (guard, preview, verify on fresh state), with the tier reported as T1.
   High-risk steps still go through the §5.4 confirmation. The tier ladder for a skill step is T1 → T2/T3 → T4
   (the audit gets a `T1` ladder); escalation out of T1 is self-healing territory (S14) and is off until then: a
   T1 step that can't be re-located fails the replay safely.
8. **Evals**: a `teach_replay` suite. Each case: a demonstration (bench element ids + values + narration), the
   replay parameters, and the expected end state. The `teach` executor resets the bench, starts a teach session,
   **demonstrates like a human** — it finds elements through VoxOS perception but posts plain, untagged CGEvents
   from its own process (`pyobjc-framework-Quartz`), so the recorder sees them exactly as user input — narrates
   (text injected with times; the STT path is covered by the voice tests), stops, auto-accepts the review,
   runs the validation run (simulated user says yes), then replays with new parameters on a reset bench and is
   judged from the bench's record only. The demonstrator's mouse events go to the HID tap; its keystrokes go
   to the bench's pid (posted at the HID tap from the eval process they never reached the field; measured, see
   DEPENDENCIES.md), so the recorder sees its typing through the AX value changes, like paste.

**Consequences.** Teaching needs a hands-off Mac in evals (the demonstrator's input and the user's would mix).
Web teaching (a DOM recorder in the VoxOS Chrome) will reuse the same event model; it is not built in S13. A
skill taught in the VoxOS Chrome would be recorded through AX but replayed through the DOM (`Senses` routes that
Chrome to T3), so its fingerprints would not re-locate and the replay would stop safely at the first step. No embeddings: skills are matched to
commands by name/title words until memory/embeddings arrive (ADR-0007).
