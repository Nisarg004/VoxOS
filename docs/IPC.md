# VoxOS IPC protocol (v1)

Implements PRD §2.2. App = `VoxOS.app` (Swift). Brain = `voxos_brain` (Python). The **brain is the WebSocket server**; the **app launches, supervises and connects to it**.

## Support directory
`$VOXOS_HOME` if set (tests use a temp dir), otherwise `~/Library/Application Support/VoxOS/`. Created with mode 0700.

## Launch handshake
1. The app generates a fresh 256-bit token (64 lowercase hex chars) **per brain launch**.
2. The app starts the brain: `<brain python> -m voxos_brain serve`, with `VOXOS_HOME` passed through when set.
   - Dev builds: `<repo>/brain/.venv/bin/python` (path baked into Info.plist key `VoxOSBrainDir` by `scripts/build_app.sh`; overridable with env `VOXOS_BRAIN_PYTHON`).
3. The app writes the token as the **first line of the brain's stdin** and keeps stdin open. The token is never passed via argv or environment variables, which other processes can read.
4. The brain binds `127.0.0.1` on port 0 (random) and writes `ipc.json` **atomically with mode 0600**:
   ```json
   {"protocol": 1, "port": 51234, "token": "<64 hex>", "pid": 4242, "version": "0.1.0"}
   ```
5. The brain prints exactly one line to stdout: `VOXOS_BRAIN_READY {"port": 51234, "pid": 4242}`. All brain logs go to stderr (JSON lines), never stdout.
6. The app connects to `ws://127.0.0.1:<port>/` with header `Authorization: Bearer <token>`. A missing or wrong token is rejected during the HTTP handshake with **401** (constant-time compare).

## Lifetime
- **stdin EOF ⇒ the brain shuts down** (removes `ipc.json`, exits 0). So the brain never outlives the app, even if the app crashes.
- SIGTERM ⇒ graceful shutdown (same cleanup).
- **Supervisor (Swift):** restarts the brain on unexpected exit with backoff 0.5 s → 1 → 2 → 4 → 8 → 10 s max. **Crash-loop guard:** 5 unexpected exits within 60 s ⇒ stop restarting, state `crashLoop`, shown in the UI with a Retry action. Each restart uses a new token.
- **Client (Swift):** reconnects on socket drop with backoff; after a brain restart it uses the new port/token from the supervisor.

## Messages
- WebSocket **text frames**, one JSON `Envelope` (shared/schemas/envelope.json) per frame: `id` (UUID), `type`, `ts` (epoch ms), optional `task_id`, `step_id`, `reply_to`, and `payload`.
- `payload` must validate against the schema registered for `type` in `shared/ipc_types.json`. Unknown type or invalid payload ⇒ the receiver replies `error` (`reply_to` = offending id; codes `bad_json`, `bad_envelope`, `unknown_type`, `bad_payload`) and keeps the connection open.
- `health.ping {seq}` from either side ⇒ `health.pong {seq, version, uptime_s, mode?}` with `reply_to` = the ping's `id`.
- Encoders omit absent optionals (no `null`s on the wire).
- `secrets.provide` payload values are **never logged** by either side.

## Requests in both directions
- App → brain: `IPCClient.request` waits for the message whose `reply_to` is the request id.
- Brain → app: `BrainServer.request(type, payload, timeout=…)` sends to the connected app and waits the same way
  (`NoClientError` if no app is connected or it disconnects; `TimeoutError` otherwise). The reply can be an
  `error` envelope, which callers check.
- The app starts receiving **before** its handshake ping completes: URLSession delivers that pong only after
  earlier frames, so a brain that talks first used to stall the connect (fixed in S3, regression test
  `testBrainThatTalksFirstDoesNotStallTheHandshake`).

## Perception (`perceive.request` → `perceive.result`, PRD §4.2)
Brain helper: `voxos_brain.brain.perception.perceive(server, goal=…, bundle_id=…, settle=…)`.
- Target: `bundle_id` if given, else the frontmost app; if VoxOS itself is frontmost, the topmost normal window of
  another app. VoxOS's own process is never walked.
- `scope`: `window` = focused window (+ open menus), `app` = all windows, `region` = focused window clipped to
  `region` (global top-left points).
- `settle: true` waits for the settle rule (no AX notification for 150 ms, at most 2 s) before reading; the
  result's `settle` says how it ended.
- Failures come back as `error` with `reply_to` = the request id and one of these codes:

| Code | Meaning |
|---|---|
| `perceive.not_trusted` | the app has no Accessibility permission |
| `perceive.no_target` | no app other than VoxOS to read |
| `perceive.own_app` | the request targeted VoxOS itself (refused, PRD §4.2 rule 1) |
| `perceive.app_not_running` | `bundle_id` is not running |
| `perceive.no_window` | the target app has no window or menu to read |
| `perceive.failed` | anything else (bad payload etc.) |

## Acting (`act.preview` → `act.execute` → `act.result`, PRD §4.3–4.5, ADR-0006)
Brain loop: `voxos_brain.loops.action` (`ActionLoop.run_step`, `PlanRunner.run`).
1. `perceive.request` with `locate: [ElementQuery]` (settled) → `located[i].candidate_id`.
2. `act.preview {action_id, label, target_frame, preview_ms, risk}` (broadcast), then wait `preview_ms`.
3. `act.execute {action_id, action: {…, target: {candidate_id, fingerprint}}, state_hash, tier, risk}` → `act.result`
   (`reply_to` = the execute id; `method` says how: `ax_press`, `ax_select`, `ax_set_value`, `ax_insert_text`,
   `safe_paste`, `key_events`, `cgevent_click`, `workspace_open`, …).
4. Verify the postcondition(s) on fresh, settled state (`voxos_brain.brain.verifier`).

`act.result.error.code`:

| Code | Meaning | Brain does |
|---|---|---|
| `no_preview` | no matching preview, shown too briefly, or `preview_ms` 0 on a risky step | bug: fail the step |
| `paused` | the guard stopped the run; waiting for `task.update` running | stop (cancelled) |
| `cancelled` | stopped while running (message: `stopped: <reason> (<ms> ms after the input)`) | stop (cancelled) |
| `rate_limited` | > 8 actions/s | retry later |
| `stale_state` | unknown `state_hash`, or the target changed since perception | re-perceive, retry |
| `not_found` | no such candidate; untargeted keys or fingerprint target without `bundle_id` | retry / fail |
| `handoff_required_secure_field` | text entry into a secure field (target or focused) | `handoff.request`, stop |
| `failed` | the AX call failed | check the postcondition, then retry |
| `unsupported` | e.g. `wait_for` (the brain evaluates it) | — |
| `permission_missing`, `timeout` | as named | fail |

Action notes: `read` returns the element's value in `act.result.value` (never a secure value); `read` with
`value: "clipboard"` and no target returns the clipboard text. Untargeted `type_text`/`key_combo` and
fingerprint-only targets need `action.bundle_id`.

**Guard messages.** `task.update` with status `running`/`planning` arms takeover detection and clears a pause;
`done`/`failed`/`cancelled`/`paused`/`waiting_user` disarm it. On a stop (Esc or `VOXOS_KILL_KEYCODE`, Stop button,
takeover, screen lock) the app sends `user.interrupt {reason}`.

## Dev/test: attach mode
`VoxOS --attach-brain` (no window, no supervisor; a background NSApplication so the guard's event monitors and the
preview overlay work; `--no-preview-overlay` hides the outline) connects to the brain described by `$VOXOS_HOME/ipc.json`, answers its
requests and exits when the brain goes away. `python -m voxos_brain perceive [--bundle-id X --goal … --settle]`
starts an in-process brain in a temporary `VOXOS_HOME`, attaches `build/VoxOS.app`, prints one `perceive.result`,
and stops both (ADR-0005).

## Gate measurement
Ping/pong round-trip is measured by the app (`VoxOS --selftest-ipc`) and by `uv run python -m voxos_brain ping` — both report p50/p95/max over ≥200 pings. Gate: p95 < 10 ms locally.
