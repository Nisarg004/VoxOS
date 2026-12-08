# ADR-0014: Browser tier (T3) v1 — CDP from the brain, guarded by the app; DOM perception in AX vocabulary

**Context.** PRD §4.3 puts T3 in the brain ("Browser DOM via Chrome DevTools Protocol (Playwright
`connect_over_cdp`, from the brain)"), with a separate "VoxOS browser profile" for Chrome. PRD §2.1 also says "the
brain never touches the screen directly", and ADR-0006 put every guard (pause, preview, rate limit, secure fields)
in the app. The two conflict as soon as the brain clicks a web page itself. S11 (Phase 5a) had to choose, and also
fix how DOM elements look to the rest of the system (planner, gates, fingerprints, verifier).

**Decisions.**
1. **CDP stays in the brain (Playwright 1.65.3, `connect_over_cdp`), as the PRD says; the app still decides
   whether an action may happen.** Before every T3 action the brain sends `act.authorize` (new IPC type, payload =
   `ActExecute` with `tier: T3`). The app runs exactly the checks of `act.execute` (`ActionExecutor.admit`: hold,
   pause, a matching preview shown for its full time and non-zero when risky, single-use previews, rate limit)
   and answers `act.result` (`method: "authorized"`) without acting. Only then does the brain perform the action
   (`BrowserSession.perform`). A refusal means nothing happens (test). Kill switch / takeover set the brain's
   interrupt event, which also cancels a DOM action still waiting for its target (test: stop wins within 1.5 s).
   *Consequence:* for T3 the guard is enforced cooperatively: one code path (`Senses.execute`) and tests make sure
   the brain never performs without the app's yes. Synthetic CDP input is not seen by the app's NSEvent monitors,
   so VoxOS's own browser actions never trip takeover; the user's real input still does.
2. **Secure fields for DOM targets are checked in the brain**, because only the brain sees the DOM:
   `set_value`/`type_text`/`key_combo`/`select_option` on an `input[type=password]` target, or untargeted keys
   while focus is in one, → `handoff_required_secure_field`. Password values never leave the page (the collector
   reports only "set / not set"; tests check the serialized `perceive.result`).
3. **The VoxOS Chrome:** `~/Library/Application Support/VoxOS/browser/chrome-profile`, launched by the brain with
   `--remote-debugging-port=0` on 127.0.0.1 (Chrome writes the port to `DevToolsActivePort`), `--no-first-run`,
   and flags that keep occluded/background windows rendering (DOM actions wait for animation frames; the VoxOS
   Chrome usually sits behind other windows). It outlives the brain (own session); the brain reuses it. Since
   Chrome 136 the debugging switches are ignored on the default profile, so the user's main profile can't be
   exposed. If every tab was closed, Chrome keeps running without a CDP context: the brain opens a blank tab
   (`PUT /json/new`) before connecting (bug found in S11's first suite run). The brain never brings the window
   to the front.
4. **One `Senses` interface** (`brain/senses.py`) for all perception and actions of the loops, verifier and task
   runner. The task's app decides the tier: the VoxOS Chrome's bundle id → T3 (DOM); everything else → the app
   (AX, T0/T2). AppleScript, app launches and the clipboard stay in the app even for Chrome. The user's own
   Chrome shares the bundle id: when a task binds to the frontmost Chrome and its pid is not the VoxOS Chrome's,
   T3 is off for that task. `act.execute`'s tier and Mission Control's tier come from the method (`dom_*` → T3).
5. **DOM perception speaks AX** (`browser/collect.js` in the page, `browser/dom.py` in the brain, mirroring
   VoxEyes `Locator`/`Pruner`/`StateHash`): roles map to AX roles (button → AXButton, password → AXSecureTextField,
   select → AXPopUpButton…), `identifier` = `data-testid` (and similar) or `id`, labels from `<label>`/ARIA,
   `nearby_text` from layout (left/above, section title) **plus the row a control sits in** (table row, list
   item, or a repeated grid row/card: "Open" in the Amberleaf row; S11 agent run). Candidate ids are `d` + 6 hex
   of the CSS path; `source: dom`. One `Fingerprint` works on both tiers (`dom.css` breaks ties). A test id on a
   wrapper that holds exactly one control names that control (counted from the DOM, so a single-element re-read
   agrees with the full read: bug found in S11).
6. **What counts as present differs from AX, on purpose:** an element is present when rendered (laid out, not
   hidden), even if scrolled out of view, because a DOM action scrolls first. Enabled controls scrolled out of
   view are candidates too, ranked below on-screen ones; controls covered by something else (a modal) are not.
   When the action loop locates its target (`reveal`), an off-screen target is scrolled into view and the page
   re-read before the preview, so the outline shows what the user sees. Freshness: the target is re-read just
   before acting and compared by an element hash that ignores position and focus (scrolling is not a change; a
   new label or value is → `stale_state`). Settle = no DOM mutation for 150 ms (MutationObserver), 2 s max.
   Relative spatial hints ("below Period") are AX-only for now; frames assume page zoom 100 %.
7. **Bench and evals:** bench-web mirrors each `data-bench-id` as `data-testid` (the DOM analogue of
   bench-native's AXIdentifier; the harness still judges by `data-bench-id`). `web_actions` (60 cases, generated)
   is the T3 counterpart of `core_actions`. The scripted and agent executors run web cases in the VoxOS Chrome,
   loading the bench page fresh per case and starting only when it shows the reset's generation.

**Not in v1:** iframes (the collector reads the top document only), Shadow DOM, page zoom ≠ 100 %, Safari (AX
only, per PRD), tier escalation (S12, with T4).

**Consequences.** T3 works with the Chrome window in the background and with the screen locked (S11 runs). All
PRD §4.5 guards still hold for browser actions except the secure-field check, which lives where the DOM is.
