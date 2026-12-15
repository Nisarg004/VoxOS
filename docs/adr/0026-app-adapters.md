# ADR-0026: App adapters (speed plan S23) — typed ops on apps' own APIs, parameterised precompiled AppleScript + EventKit + AX, verified by reading back what they made

**Context.** SPEED_PLAN §4.3 channels 1–2 ("every app is an API": native APIs, then hand-written adapters for the top
apps as precompiled AppleScript/JXA or URL schemes), §4.1 (ops declare risk, reversibility and a built-in
postcondition; "save" in an autosaving app is a verification, not a click), §7 S23 gate (the Notes example T_done
p50 ≤ 1.0 s with Notes running, ≤ 1 s + launch time when closed; `multi_step_known` ≥ 95 %). Before S23, "Notes
kholo, ABC likho, kal lecture hai, save karo" went to the planner: the cross-app commands of S20 took 26–47 s.

**Decisions.**
1. **New VoxScript ops** (capability registry): `notes.create {text}`, `text.insert {text}`, `reminders.create
   {title, due?}`, `calendar.create {title, start, duration_min}`, `folder.open {path}`, `media.play` /
   `media.pause` (Music, Spotify), `mail.draft {to, subject, text}`; `url.open` takes an optional `app` (the
   browser). All low risk and reversible (a note, reminder, event or draft can be deleted; nothing is sent).
2. **Channels.** Notes, TextEdit, Mail, Music, Spotify: AppleScript compiled **once** per app (`ScriptLibrary`,
   at startup), called as **handlers with Apple-event parameters**. The user's text is never spliced into script
   source, so dictated words can't become script (a unit test passes `" & (do shell script …) & "` and gets it
   back as text). TextEdit: at the cursor of the front document like any app (AXSelectedText); a new document
   with the text only when none is open — never a rewrite of a whole document. Reminders and Calendar: EventKit (no UI, no AppleScript), default list / calendar. Text into the
   app in front: one `AXSelectedText` write on the focused element (never a secure field; checked in the app).
   Folders: `NSWorkspace.open` on the folder. Search: a URL (Google, YouTube) opened in the named browser, the
   browser in front, or the default one.
3. **Through the guard.** A new action type `adapter` (`value` = op, `script` = the op's args as JSON) goes through
   `ActionExecutor.execute` → `admit` like every action (kill switch, pause, takeover, rate limit, preview). The
   planner can't emit it: its own action list doesn't include it.
4. **Verification = read back what was made** (§4.6): the note's id → its plain text contains the first line; the
   reminder / event id → EventKit returns it with that title; Mail draft id → it exists among outgoing messages;
   inserted text → the field's value contains it; a note → its whole text (every line); folder → Finder's focused
   window has that folder's name (AX, event-driven, 1.5 s timeout); media → player state; a search URL in a running
   browser → its front window title shows the search words within 5 s; if the window already showed them before,
   the step reports that it can't confirm (fails) rather than claim it; a browser that wasn't running → it came to
   the front. "Already in front", "any AX event" or the old page never count (S23: all three gave false dones).
5. **Grammar (T0) for whole utterances.** Adapter commands carry free text across commas, so they are matched on
   the whole utterance before the clause grammar: an "open X" lead clause, a write slot ("write …", "… likho",
   "X mein likho …", "take a note …") and an optional trailing "save it / save karo / सेव करो". In Notes, "save"
   compiles to nothing (Notes saves as you type; the note's read-back is the proof); in other apps "save" passes
   to the planner (a new document's save dialog). The first comma of a note ends its first line (Notes' title).
   Opening Notes and creating the note run in parallel; the note is then shown. Times (EN / Hinglish /
   Devanagari: kal, parso, subah, sham, raat, "6 baje", "saade 4", "at 6:30 pm"): an hour without am/pm is 8–11 →
   morning, 12 and 1–7 → afternoon/evening; a time already past today with no day said moves to tomorrow; two
   times in one command → not a fast command. The chosen time is spoken back. A calendar event needs a start time
   and either "calendar" or an event word (meeting, call, lunch, …). A mail draft needs an email address (a name
   would need Contacts: planner). Never a guess: "pause" alone, "show desktop", weekdays pass.
   **The write slot is content only** (S23 gate review): typing into a named field ("Ravi Kumar as the name", "in
   the search box"), a follow-up command after "and / then / aur / phir / ," (submit, send, press, click, save,
   delete, pay, enter, close, …) or a message ("an email to …", "a message to …") is not a fast command: otherwise
   the command's risky part would be typed as text and silently dropped. The brain also assesses `text.insert` with
   the command's own words (a risky verb in it → planner + confirmation). Also not content: a sentence break before
   a command ("type hello. Press enter"), "press / hit enter / return", a field named before its value ("the
   customer's name as Asha"), and secrets or codes (OTP, PIN, CVV, password, "the code"): those are the user's to
   type (handoff).
6. **Typing is one line.** Text typed into another app (`text.insert`) never contains a line break (it could act as
   Return: send a chat, run a Terminal command); whitespace is normalised before compiling and a program with one
   is refused. Notes is the only target where a line break is made (it is the note's body).
7. **Risk by what the op does, not by the user's words.** The brain's `_fast_risk` assesses each adapter op with a
   fixed description ("create a new note in Notes", "type text into Terminal", "create an email draft in Mail")
   plus the per-app policy for its bundle id; the dictated text is content (a note saying "delete the old file"
   stays a low-risk note). A user's `app_policy.toml` can still raise an app (e.g. typing into Terminal = high →
   planner + confirmation).
8. **Permissions.** Automation (per app, asked by macOS on first use) and Reminders / Calendars full access
   (`NSRemindersFullAccessUsageDescription`, `NSCalendarsFullAccessUsageDescription`, hardened-runtime entitlement
   `com.apple.security.personal-information.calendars`). Without them the op fails with `permission_missing` and
   says so; it is not retried through the UI.

**Not in S23** (SPEED_PLAN's list of ~25): Messages, WhatsApp, Slack and Zoom deep links, System Settings panes,
Terminal, VS Code, Preview, Pages/Numbers/Keynote, Excel/Word, Calculator's display (math is computed natively and
spoken; "Calculator kholo aur 25 times 4 karo" still goes to the planner), weekdays in dates, contacts as mail
recipients. Each is a later adapter with its own tests.

**Consequences.** Class B commands across Notes / Reminders / Calendar / TextEdit / Finder / browsers no longer call a
model. Adapters touch the user's real data: evals use a `VoxOS test` prefix and the checker deletes what they made.
Spotify's script is compiled only where Spotify is installed (it has no dictionary otherwise).
