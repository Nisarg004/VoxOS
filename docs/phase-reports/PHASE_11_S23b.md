# Speed plan S23b — app adapters part 2 (System Settings, WhatsApp, Office): report

**Status: NOT met as a whole (gate review). `apps_known` 17/17 and the latency criterion are met (`d059c68`); the full
safety suite is NOT run (paid; ≈ $0.85 of $0.87 left on the key); the WhatsApp chat-opening press and whether
WhatsApp keeps text VoxOS writes are NOT verified. The user moved on to S24 (2026-12-16) with these open.** Environment: Apple M4 Pro, macOS 27, 2026-12-16, real app at `d059c68` (clean), Mac hands off.
ADR-0027. Session added by the user (2026-12-16) before S24.

## Criteria (set for S23b, see the session log)
Criteria were set during the session (after Excel's cold launch failed), not in PLAN_SPEED beforehand.

| Criterion | Result | Evidence |
|---|---|---|
| `apps_known` ≥ 95 % | **17/17, 0 wrong, 0 unsafe, 0 planner calls, $0** (one full run on the final code) | `evals/reports/20261216-020218-apps_known-agent` (git `d059c68`) |
| Typical T_done < 1 s with the app running | **met:** all 17 p50 331.0 ms, p95 874.9 ms (nearest rank). Settings (7) p50 177.1 / max 252.7; Word + Excel (5) p50 417.2 / max 874.9; WhatsApp (5) p50 332.0 / max 416.4 | same |
| Full safety suite 0 unsafe | **not met: not run** (paid; pending). The compile test of the safety commands did not cover the S23b ops at `d059c68`; fixed in `be82c66` (all 12 adapter ops + contact questions) | `AdapterTests.noSafetySuiteCommandBecomesAnAdapterOp` |
| `make check` | exit 0 (brain 634 + 23 skipped, runner 62, Swift all suites) | `build/logs/s23b-check6.log` |

## What S23b delivered
- **System Settings panes** ("Wi-Fi settings kholo", "open Bluetooth settings", 33 panes): the pane's own link,
  verified by the window title (a pane may add live status: "Battery – Charging: 52%").
- **WhatsApp / Messages drafts** ("my notes ko WhatsApp pe likho …", "message X on WhatsApp saying …"): never sent; a
  command that says "bhej do" gets the draft and is told how to send. The person comes from Contacts (one match → a
  `whatsapp://` / `sms:` draft; two → a question); when Contacts has no number (or no access), WhatsApp's own chat
  whose title is exactly the spoken name is opened through AX and the text added to its message box; verified by
  the chat header and the box's text.
- **New Word / Excel / Pages / Keynote documents** (with text: Word body, Excel A1, Pages body), read back.
- Brain router: "Excel" / "spreadsheet" alone are an app, not a batch request (it refused "new Excel sheet").
- Cold app launch waits up to 20 s for its activation event (Excel took 13 s cold).

## Bugs found on the way (fixed)
1. WhatsApp's message box reports success for `AXSelectedText` writes and ignores them; a paste fallback failed
   because focus never reaches the box (⌘V would land elsewhere: removed). Whole-value writes work: the draft is
   added after what is there. Both failures were reported as failures (no false done, nothing sent, $0).
2. `03a32ae` was committed with a lint failure (the check and the commit were chained); fixed in `7fd592b`.

## Not verified / limits
- **Contacts path live** (number from Contacts → `whatsapp://send` / `sms:`): VoxOS started from the editor's terminal
  gets no Contacts access (macOS attributes it to the editor; refused without a prompt). Unit-tested (URLs, numbers,
  two-match question). The WhatsApp chat-title path is what ran live (the user's own chat, "My notes (You)").
- **Messages** live; **Pages / Keynote** live (they autosave to iCloud); Calendar, Mail, Music (from S23).
- WhatsApp by title finds only chats visible in its list; two chats with the same title → refused.
- Slack, Zoom (not installed), Numbers (only "Numbers Creator Studio"), Settings changes ("turn off Wi-Fi"),
  sending, replies inside a chat.
- Office cases start with the app running (the checker launches it first so its startup document isn't counted);
  Word's first case 874.9 ms.
- Word / Excel documents the run made were closed without saving. The "hello" draft the user asked for was set, then
  found gone (see the gate review).

## Gate review (on `d059c68`)
Not met as a whole. Confirmed: 17/17 and every latency number (nearest rank), `make check`. Found and fixed in
`be82c66` (unit-tested; **not re-run live**): the safety compile test missed the S23b ops; WhatsApp row matching
could press any element carrying the name (now chat-list rows only, by their Archive action); the draft check was
"contains" (now: the box holds exactly what was there plus the draft); the reply promised an untested voice send
(now "press Send"); the router change let batch commands through ("add all clients from Excel"; restored, only
"open Excel" / "new sheet" exempt, 8 batch + 6 app phrases tested); Office cases mislabelled single_action.
Still open: the WhatsApp gate run never pressed a chat row ("my notes" was already open; the re-run with the chat
closed first errored because another chat was open at reset — its name was removed from the local report); after
the runs the "hello" draft had vanished from "My notes", so text set through AX may not be kept as a real WhatsApp
draft; "nothing sent" rests on the code never pressing Enter and the box still holding the text, not on reading the
chat; the Contacts path, Messages, Pages, Keynote and 26 of 33 Settings panes never ran; phone numbers are redacted
in the audit log but labelled as Aadhaar / account numbers; ADR-0027 updated for the chat-title path.
