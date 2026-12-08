# ADR-0015: Vision tier (T4) v1 and the escalation policy — window captures in the app, OCR first, VLM last, one tier at a time

**Context.** PRD §4.3 (T4: "ScreenCaptureKit screenshot → OCR + VLM grounding → coordinate click via CGEvent";
"Escalate one tier at a time, at most 2 retries per tier… Never jump straight to T4 when T2/T3 data exists"),
§4.2 rule 1 (own-window exclusion), §3.1 (cloud vision belongs to Cloud mode), Phase 5 gate (no-label view ≥ 85 %
via T4; escalation never skips a tier, by log audit; per-app tier preference learning).

**Decisions.**
1. **Capture in the app, one window.** `vision.capture` (brain → app) → `vision.result`: ScreenCaptureKit
   screenshot of the target app's frontmost normal window (`SCContentFilter(desktopIndependentWindow:)`), so
   VoxOS's own overlays are never in it; refusing VoxOS's own bundle outright. On-device OCR with Apple Vision
   (`.accurate`, no language correction), boxes converted to global points. English by default; Hindi
   (`hi-IN`) only when the text sought is Devanagari (its model took ~11 s to load on first use). The JPEG
   (≤ 1600 px wide) is returned only when a VLM will look at it. A state hash = window id + frame + 32×32
   grayscale thumbnail. The app keeps the last 8 captures.
2. **Point targets.** `ActionTarget.point` (schema addition). `act.execute` with a point needs the capture's
   state hash and `bundle_id`, and runs after the usual guard (`admit`: hold, pause, preview, rate limit). Then:
   the app is activated (many apps ignore a first click while inactive), its frontmost window must be the
   captured one at the same frame, the app that would receive a click at the point must be the target —
   **asked with an AX hit test** (`AXUIElementCopyElementAtPosition`), not the window list (S12 live run: the Dock
   keeps a transparent full-screen window above everything, so a window-list check always said "covered") —
   and a fresh capture must match the stored one around the point (16×16 grayscale of an 80-pt square, mean
   difference ≤ 12/255), else `stale_state`. Text at a point: click, then the secure-field check on the AX focus,
   ASCII as key events to the pid, anything else by paste with the clipboard restored (never non-ASCII key
   events, PRD §4.4). Methods `vision_*` → tier T4 in Mission Control.
3. **Deterministic before models.** A step's target text (fingerprint title/label) is looked up in the OCR
   boxes: exact match, then whole words. Two or more equal matches are ambiguous: not clicked. Only when OCR finds
   nothing (icons, images) does the VLM ground it: screenshot + goal + the OCR text → `{found, x, y, confidence}`
   (strict JSON); points below confidence 0.6 or outside the image are not used. `vlm_judgement` and
   `ocr_text_contains` postconditions work the same way (capture → OCR or VLM).
4. **Cloud vision follows the PRD's modes:** `[vision] vlm = "auto"` sends screenshots to the cloud VLM only in
   Cloud mode (screenshots can't be PII-redacted like text); "on" / "off" override. OCR never leaves the Mac.
   Evals set it per run (`VOXOS_EVAL_VLM=on`).
5. **Escalation policy** (`loops/action.ActionLoop`): a step starts on its base tier (T0 for app-level actions,
   T3 for the VoxOS Chrome, T2 otherwise). It moves to T4 only when (a) the step allows it
   (`on_fail: escalate_tier`), (b) the vision tier is on, (c) it is a targeted pointer/text action, and (d) the
   base tier never performed the action — an action that happened but failed its postcondition is never redone
   on another tier (it could happen twice). A base-tier "target not found" stops that tier at once: its locate
   already waited the whole step timeout. At most 2 retries on T4. Every step records its tiers
   (`StepResult.tiers`: tier, attempts, result, how T4 found the target); `brain/tiers.audit` checks the
   record against the step's ladder (T2→T4 or T3→T4; never T4 first; never past a tier that succeeded; ≤ 3
   attempts a tier). Eval reports carry the records and the audit.
6. **Per-app tier preference without skipping:** `memory/tiers.TierMemory` (SQLite, `tiers.db` in the support
   dir) records each step's tiers per app. When an app's base tier found nothing in its last 3 steps and T4 then
   succeeded, the base tier is still tried but with one look instead of waiting out the step timeout (`quick`
   in the record). Any base-tier success resets it.
7. **Secure fields without AX:** a text step whose target or goal names a password/PIN/OTP/CVV (also in
   Hindi) is handed off on T4 before any capture; after the focusing click the AX focus is checked too.
8. **Bench:** bench-native's no-label screen (Canvas, hidden from AX) gains two icon-only buttons (star,
   refresh; SF Symbols, no text) and drawn status lines, so OCR can read results back. Suite
   `vision_nolabel.yaml` (generated, 18 cases).

**Consequences.** T4 needs Screen Recording (granted to the process that runs VoxOS) and an unlocked screen with
the target window visible; it moves the real pointer, so user input during a T4 step pauses the run as any other
takeover. The first OCR in a process loads Vision's model (≈ 25 s cold in a fresh test process, ~150–230 ms
warm). Not in v1: multi-window apps beyond the frontmost window, a second display (frames are per window, so it
should hold, but untested: no second display here), OCR for text the VLM must also read in Hindi.
