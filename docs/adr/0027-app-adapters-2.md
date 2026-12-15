# ADR-0027: App adapters, part 2 (speed plan S23b) — System Settings panes, message drafts via Contacts, new Office / iWork documents

**Context.** S23 (ADR-0026) covered Notes, TextEdit, Reminders, Calendar, Finder, search, Music and Mail drafts. The
user asked (2026-12-16) for WhatsApp, Messages, System Settings and Office before S24. Slack and Zoom are not
installed on this Mac, so nothing for them is built (it could not be verified).

**Decisions.**
1. **Ops.** `settings.open {pane, pane_title}`: the pane's own `x-apple.systempreferences:<extension id>` link (ids
   read from `/System/Library/ExtensionKit/Extensions`, macOS 27); verified by System Settings' focused window title
   (compared loosely: "Wi‑Fi" has a non-breaking hyphen). `message.draft {to, handle, text}`: WhatsApp
   (`whatsapp://send?phone=<digits>&text=…`) and Messages (`sms:<handle>?body=…`); verified by the draft text in
   the app's focused text field (its composer). `document.create {text?}`: Word, Excel, Pages, Keynote through
   precompiled AppleScript handlers (Word: content of the new document; Excel: cell A1; Pages: body text; Keynote:
   no text), verified by reading the new document back by its name.
2. **Nothing is sent.** A message op only drafts. A command that also says "send / bhej do" gets the draft and is
   told how to send ("say 'send it'"): sending is the per-app policy's high-risk step (planner + confirmation).
   The brain assesses `message.draft` as "write a draft in <app> without sending it" (low risk).
3. **People come from Contacts, on the Mac.** The compiler asks the responder for a named person
   (`needContact`); Contacts (`CNContactStore`, new `NSContactsUsageDescription` + hardened-runtime entitlement
   `com.apple.security.personal-information.addressbook`) returns people whose full name, first name, last name or
   nickname is exactly the spoken name. One usable number → the draft; two or more people or numbers → a one-word
   question (the same `ask` as two apps; the pick comes back as `contact:<handle>`); none → the planner. WhatsApp
   needs a phone; a number without a country code is completed only for the user's own region when unambiguous
   (India: 10 digits or 0 + 10 → 91…), else not used. Numbers stay on the Mac on the fast path (local IPC) and are
   redacted in the audit log.
4. **The messaging app must be named** (WhatsApp, Messages, iMessage, SMS): "Ravi ko message karo" passes (no default
   app is guessed). Message text is content only (ADR-0026 §5: no field, follow-up command, OTP / code).
5. **Order.** Message and document commands are matched before the write grammar ("Ravi ko WhatsApp pe X likho" and
   "Word mein X likho" end like a write command).

**Not in S23b.** Slack, Zoom (not installed), Numbers (only "Numbers Creator Studio" is installed), Settings
*changes* ("turn off Wi-Fi": a change, not a pane → planner), replying inside a chat, Excel cells other than A1,
sending.
