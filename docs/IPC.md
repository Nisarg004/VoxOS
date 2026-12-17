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
| `mode_refused` | Guide mode: the app refuses every action with an effect (ADR-0030) | stop (cancelled) |
| `dry_run` | Dry-run mode: every check passed, nothing was done | stop (cancelled) |
| `busy` | another VoxOS copy holds the acting lock | stop (cancelled) |

Action notes: `read` returns the element's value in `act.result.value` (never a secure value); `read` with
`value: "clipboard"` and no target returns the clipboard text. Untargeted `type_text`/`key_combo` and
fingerprint-only targets need `action.bundle_id`.

**Acting modes (ADR-0030).** The app sends `mode.state {mode, drive_allowed}` on connect and on every change
(`dry_run`, `background` default, `drive` opt-in, `guide`). In `dry_run`/`guide` the brain only sends `act.preview`
(labelled "Would: …" / "Step N: …") and never `act.execute`; the app enforces the mode either way. `method` gets
the suffix `_returned` when a Background click put the pointer back.

**Guard messages.** `task.update` with status `running`/`planning` arms takeover detection and clears a pause;
`done`/`failed`/`cancelled`/`paused`/`waiting_user` disarm it. On a stop (Esc or `VOXOS_KILL_KEYCODE`, Stop button,
takeover, screen lock) the app sends `user.interrupt {reason}`.

## Browser tier (`act.preview` → `act.authorize` → DOM action, PRD §4.3 T3, ADR-0014)
For the VoxOS Chrome the brain reads the DOM and acts over CDP itself (`voxos_brain.browser`, routed by
`voxos_brain.brain.senses.Senses`), but the app's guard still admits every action:
1. DOM perception in the brain (no `perceive.request`): candidates carry `source: "dom"`, ids `d…`, AX roles.
2. `act.preview` exactly as for `act.execute` (the app outlines the element; frames are global screen points).
3. `act.authorize` (payload `ActExecute`, `tier: "T3"`) → `act.result`: `ok: true, method: "authorized"`, or the
   same refusals as `act.execute` (`paused`, `no_preview`, `rate_limited`; `unsupported` for a tier other than T3).
   The app performs nothing.
4. Only after `ok`, the brain performs the action (`method`: `dom_click`, `dom_fill`, `dom_select`,
   `dom_set_checked`, `dom_insert_text`, `dom_key`, `dom_goto`, `dom_read`, …). Secure-field refusals
   (`handoff_required_secure_field`) and `stale_state` come from the brain here.

## Vision tier (`vision.capture` → `vision.result`, point targets; PRD §4.3 T4, ADR-0015)
- `vision.capture {bundle_id, ocr?, ocr_languages?, include_image?, max_image_width?}` → `vision.result
  {bundle_id, pid, window_title, window_frame, state_hash, timestamp, image?, ocr[{text, frame, confidence}],
  stats}`: one window of the app (never VoxOS), frames in global points, image as JPEG base64 with
  `points_per_pixel`. Errors: `vision.permission_missing` (Screen Recording), `vision.no_app`,
  `vision.no_window`, `vision.own_app`, `vision.failed`.
- `act.execute` with `action.target.point {x, y}`, `state_hash` = the capture's, `tier: "T4"`, `action.bundle_id`:
  after the guard, the app checks the window (same id and frame), the app under the point (AX hit test) and the
  pixels around the point against the capture → `stale_state` otherwise. Methods: `vision_click`,
  `vision_double_click`, `vision_right_click`, `vision_type`, `vision_paste`, `vision_key`.

## Teach mode and skills (PRD §7.2, ADR-0016)
- `teach.record {session_id, action: start|stop, bundle_id?}` (brain → app) → `teach.status {session_id,
  recording, bundle_id?, app_name?, events?, error?}` (reply). Empty `bundle_id` = the frontmost app that isn't
  VoxOS; VoxOS itself is refused. On stop, `events` = how many `teach.event`s were sent, so the brain waits for
  the last one. An unsolicited `teach.status {recording: false, error}` means the taught app quit.
- `teach.event {session_id, seq, t_ms, kind, bundle_id, target?, value?, keys?, note?, before_hash?, after?}`
  (app → brain): `kind` = `click | double_click | right_click | set_value | key_combo | secure_focus |
  other_app | unsupported`. `target {fingerprint, frame, value?, secure?, enabled?, hit_checked?}` (the
  Perceiver's fingerprint; never a secure field's value). `after {state_hash, target_present, target_value,
  window_title, appeared[Fingerprint], appeared_text[], disappeared_text[], settle}`.
- `teach.control {action: start|stop|cancel, bundle_id?}` (app → brain): the Teach menu item and the teach
  pill's Done / Cancel.
- `skill.review {request_id, skill, title, app_name?, steps[{id, label, detail?, risk, params?, warning?}],
  params[{name, label?, type, example?}], warnings?, timeout_ms?}` (brain → app) → `skill.review.result
  {request_id, outcome: save|discard, title?, edits?[{step_id, label?, delete?, risky?}], fixed_params?}`.
  No answer before the timeout = discard.
- `confirm.request` with `kind: "step"`: the validation run's per-step confirmation (watch mode). The request
  before it (id prefix `ready-`) asks the user to put the app back where they started.
- `confirm.request` with `kind: "batch"` (ADR-0017): run a skill for every row of a file; `readback` lists the
  column → parameter mapping with row 1's values. Risky steps inside still confirm per row (`kind: "risk"`).
- Self-healing asks with `choice.request` (flow G: "I can't find what this step used … Which one is it now?",
  the models' picks + "None of these: stop"); a healed high-risk step is confirmed with `kind: "risk"`.

## Voice (PRD §6, ADR-0009, ADR-0010)
- **Push-to-talk:** app → `voice.event` `ptt_start` (utterance_id) → `audio.frame`s (16 kHz PCM16, 100 ms, tagged
  with the utterance) → `ptt_end` (or `ptt_cancel` for taps < 150 ms). Key-down during a run trips the guard (reason
  `voice`). The brain streams to Sarvam and answers with `ui.state` (captions), `earcon`, `speak`.
- **Hands-free:** brain → `voice.listen {mode: run|answer|off, hold_on_speech, max_utterance_ms}`. The app segments
  mic audio with its VAD and sends `voice.event speech_start {hands_free: true, held}` → frames → `speech_end`
  (`detail` `vad` or `forced`). `held: true` = the guard is on hold (the next `act.execute` waits).
- **Hold verdict:** brain → `voice.hold {action: release|pause, utterance_id, reason}`. `pause` trips the guard
  (reason `voice`); held actions are then refused with `paused`. Every held utterance gets exactly one verdict; the
  app turns a hold older than 6 s into a pause.
- **Answers:** a final transcript while a `confirm.request` / `choice.request` / `handoff.request` is open resolves
  it as a `user.response` with `via: voice` would; clicks still work.
- **Playback:** `speak.audio_b64` (WAV) or text (AVSpeech); the app reports `playback_*` and mutes hands-free
  listening while it speaks.
- Dev/test: `VOXOS_VOICE_INJECT=<wav>` (push-to-talk, 2 s after start), `VOXOS_HANDSFREE_INJECT=<wav>` (fed into
  hands-free listening on each SIGUSR1), `VOXOS_MIC=off` (never open the real mic), `VOXOS_PTT_HOTKEY=off`.

## Face: run state, questions, buttons (PRD §11.2, ADR-0012)
- **`task.update`** (brain → app) on every change: status `planning` while perceiving/planning, `running` with the
  step about to run marked `running` and named in `current_step_id`, `waiting_user` before a question, and a final
  update (`done` / `failed` / `cancelled` / `paused`) carrying `summary` and `outcome`. Steps carry `tier`,
  `confidence` (decision gate p) and `latency_ms` once done. `started_at_ms` is the task's wall-clock start. After an
  interrupt the brain sends no more `running` / `planning` updates (the app clears its guard's pause on those).
- **Questions:** `confirm.request` / `choice.request` / `handoff.request` → the app shows a trust card → a click sends
  `user.response {via: click}`; a spoken answer resolves the same request in the brain. Either way the brain then
  sends **`request.closed {request_id, outcome: answered|timeout|cancelled, kind?, via?}`** and the card closes.
  A timeout is always a cancel.
- **`command.text {text, bundle_id?}`** (app → brain): a typed command; runs like a spoken one but is not marked
  spoken. Refused (spoken "answer the open question first") while a question is open.
- **`run.control {action: pause|resume|stop, task_id?}`** (app → brain): the app trips its guard (reason
  `stop_button`) before sending pause or stop. pause → the task pauses with its checkpoint; stop → cancelled (a
  paused task is cancelled and a final `task.update cancelled` is sent); resume → continues a paused task from its
  checkpoint.
- The app derives the Pulse from these messages plus its own guard and ear events (ADR-0012); `ui.state` from the
  voice loop adds captions, intent chips and hints.

## Console, Settings, Onboarding (app → brain requests, ADR-0013)
Each is a request; the brain replies with `reply_to` = the request id.
- **`runs.query {task_id?, limit?}` → `runs.result {runs[], stats, detail?}`**: recent tasks from tasks.db (newest
  first), measured stats (today, last 7 days: total / done / failed / cancelled, success rate, median done time;
  tasks needing the user), and with `task_id` that task's checkpointed steps, notes and usage. Since S16 the list
  also has batch runs (`intent: "batch"`, from their checkpoints), and the detail carries `timeline[]` (the audit
  records as events: `ts_ms`, `end_ms`, `kind`, `label`, `status`, `tier`) and `recording` (path, `started_ms`,
  `ended_ms`, gaps, `intact` = the file's SHA-256 matches the audit record) for the replay player (ADR-0019).
- **`config.get {}` / `config.set {changes[]}` → `config.result {path, settings[], error?, restart_required?}`**:
  settings as a flat typed list. `config.set` is all-or-nothing: a key outside the registry, a read-only key, a
  wrong type or an out-of-range value sets `error` and writes nothing.
- **`providers.check {}` → `provider.status`**: planner and second opinion via OpenRouter `GET /key` (free), Sarvam
  key presence for STT/TTS, the local selector as loaded / "loads on the first command".
- The brain sends requests to its **most recent** connection (insertion-ordered since S10).
- **`privacy.query {verify_audit?}` → `privacy.result {stores[], audit, app_policy[], policy_file?, deleted?,
  error?}`** (ADR-0018): every local store with location, size, items, retention days and oldest entry; the audit
  chain (`verified`, `ok`, `records`, `reason`); the per-app risk policy in force (read-only in the app).
- **`privacy.delete {confirm: "delete all local data"}` → `privacy.result` with `deleted`**: sent only after the
  app's own confirmation dialog; the phrase must match exactly. Refused (`error`) while a task runs. Keeps
  config.toml, app_policy.toml and API keys; the audit chain continues with a `data_deleted` record.

- **`memory.query {}` / `memory.forget {entity_id? | phrase?}` → `memory.result {entities[], phrases[], forgotten?,
  error?}`** (ADR-0020): Console > Memory. Phrases carry their pick counts and whether they are `learned` (used
  for matching). Forget deletes for good; refused (`error`) while a task runs.

## Run recorder (brain → app, PRD §8, ADR-0019)
- **`record.control {action, run_id, …}` → `record.status`**: `start` (with `path`: a new `.mov` inside a folder
  named `recordings`; `bundle_id` picks the display; `fps`, `max_width`, `max_seconds`) answers once the first
  frame is in (`state: recording`, `started_ms`) or `state: failed` with `error` (e.g. no Screen Recording
  permission; the run goes on unrecorded). `pause {reason}` / `resume` blank the video (handoffs). `stop` finishes
  the movie, writes the sidecar `<run_id>.json` (the final status) and answers `state: stopped` with `started_ms`
  (wall clock at video offset 0), `ended_ms`, frames, size, display frame and `gaps[]`. The app blanks frames by
  itself while secure input is on (`reason: secure_input`) and finishes every recording if the brain goes away.
- `VoxOS --replay-frames <movie> --display x,y,w,h --at ms,… [--crop x,y,w,h]` (dev/test): decodes frames the way
  the player seeks and prints their OCR as JSON (the replay sync check).

## Dev/test: attach mode
`VoxOS --attach-brain` (no window, no supervisor; a background NSApplication so the guard's event monitors and the
preview overlay work; `--no-preview-overlay` hides the outline; `--face` shows the whole face: Pulse, voice bar,
Mission Control, trust cards; `--face-only` shows only the face and answers nothing, `--face-record <dir>` writes the
face's journal and frames, `VOXOS_FACE_SCRIPT` answers cards like a click (flow recordings)) connects to the brain described by `$VOXOS_HOME/ipc.json`, answers its
requests and exits when the brain goes away. `python -m voxos_brain perceive [--bundle-id X --goal … --settle]`
starts an in-process brain in a temporary `VOXOS_HOME`, attaches `build/VoxOS.app`, prints one `perceive.result`,
and stops both (ADR-0005).

## Gate measurement
Ping/pong round-trip is measured by the app (`VoxOS --selftest-ipc`) and by `uv run python -m voxos_brain ping` — both report p50/p95/max over ≥200 pings. Gate: p95 < 10 ms locally.
