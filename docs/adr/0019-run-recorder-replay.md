# ADR-0019: Run recorder and replay player — display recording with a wall-clock timeline, blanked secure input, replay synced to the audit timeline

**Context.** PRD §8 ("Run recorder: screen recording of the active display during runs (opt-in, on by default
for batch runs, retention configurable, default 14 days), synced to the step timeline for replay"), §11.2
(Console > Runs: "list + replay player synced to timeline"), §14 (privacy defaults: "screen recordings only
during runs, opt-in, with retention limits"), §12 Phase 7 gate ("replay of any run plays in sync with its
timeline"). Phase 7b (S16); 7a is ADR-0018.

**Decisions.**
1. **The brain decides when, the app records.** New IPC: `record.control {action: start|stop|pause|resume,
   run_id, path?, bundle_id?, fps?, max_width?, max_seconds?, reason?}` → `record.status {state, path,
   started_ms, ended_ms, frames, width, height, bytes, display_id, display_frame, gaps[], error?}`.
   `trust/recorder.RunRecorder` sends it from `TaskRunner` (after the app is bound, before the skill or plan;
   stopped in `finally`, after the `end` record) and from `BatchRunner.run` (one recording per batch).
2. **What is recorded (user decision, S16): the display the run's app is on, with VoxOS's overlays.** The
   target preview, Pulse and cards stay in the video, so a replay shows what VoxOS was about to do before each
   action. VoxOS's own **standard windows** (window layer 0: Console, Onboarding, review) are excluded, and the
   exclusion is refreshed every 2 s as windows open. The cursor is shown. Default 10 fps, at most 1920 px wide,
   H.264 in a `.mov`, a key frame every 2 s (cheap seeking), stops by itself after `max_seconds` (default 1 h).
3. **The clock.** ScreenCaptureKit stamps each frame with the host time it was composed at. The writer
   (`VoxEyes/RecordingWriter`) starts the movie's session at the first frame's time, so **video offset 0 = the
   first frame**, and records that frame's wall-clock time as `started_ms` (wall now − (host now − frame time)).
   A quiet screen sends no frames; frames keep their own times, so nothing shifts. At stop the last frame is
   held until the stop time (`endSession`), so the movie lasts `ended_ms − started_ms`. Replay therefore maps
   any audit event at wall time W to offset `W − started_ms`. Step records gained `started_ms` (the end is the
   record's own time); older records fall back to end − step latency.
4. **Privacy.**
   - **Opt-in for ordinary runs:** `[flags] run_recorder = false` by default (Settings > Privacy & data >
     "Record runs (screen)"). **Batches on by default:** `[recorder] batches = true` (PRD §8). Retention:
     `[privacy] recordings_days = 14` (ADR-0018 retention already prunes the folder by age; "Delete all local
     data" removes it).
   - **Secure input blanks the video**, decided in the app on every frame: while `IsSecureEventInputEnabled()`
     (a password field has focus anywhere), real frames are dropped, one black frame starts the gap, and the gap
     `{from_ms, to_ms, reason: "secure_input"}` is kept in the sidecar. Independent of the brain, like the
     app's other guards (ADR-0006).
   - **Handoffs pause the recording** (`reason: "handoff"`): what the user types for an OTP or a login is
     never recorded, even outside a secure field.
   - Files are 0600 in a 0700 folder; a recording never overwrites a file; the app only writes a new `.mov`
     inside a folder named `recordings` (anything else is refused).
   - Limitation: everything else visible on that display during the run (other windows, notifications) is in
     the recording. That is why ordinary runs are opt-in. "Hide during screen sharing" is not built.
5. **Integrity.** On stop the brain hashes the movie and appends a `recording` audit record (file, SHA-256,
   bytes, frames, started/ended, gaps); `recording_start` / `recording_failed` records too. The Console shows
   "Recording matches the audit log" or "This recording was changed after it was recorded". Since the audit
   chain is hash-linked (ADR-0018), a swapped file is detectable as long as the chain is intact.
6. **Never stops a run.** No Screen Recording permission, no display, a timeout: the run goes on unrecorded,
   with a `recording_failed` record and a "Not recorded: …" line in the timeline.
7. **Resumed runs are segments.** A resumed task (or batch) records `<id>-r1.mov`, `<id>-r2.mov`, …; the
   Console plays the latest segment against the whole timeline (events outside it are listed, not seekable).
8. **Replay player** (`VoxFace/ReplayPlayer.swift`): `runs.query` detail now carries `timeline[]` (audit
   records → command, plan, step with start/end/tier/status, confirm, choice, handoff, skill, batch rows, end,
   …) and `recording {path, started_ms, ended_ms, gaps, intact}`. AVKit `AVPlayerView`; a 100 ms periodic time
   observer highlights the event on screen; clicking an event seeks to 300 ms before it (so the target preview
   is in view); gaps show "Not recorded: a password field had focus" over the video. Runs without a recording
   still show the timeline. Batch runs are now listed in Runs (from their checkpoints).
9. **How "in sync" is measured** (`evals/runner/voxos_evals/replay_sync.py`, `make eval-replay`): agent runs
   on bench-native with `VOXOS_EVAL_RECORD=1`; judged from the bench's own record and the movie, never VoxOS's
   perception. Every step inside the video; movie duration = `ended_ms − started_ms` (± 150 ms); SHA-256
   matches the audit; and for every value the bench recorded being typed (wall time `reset_epoch_ms + t_ms`,
   new bench field), frames decoded the way the player seeks (`VoxOS --replay-frames`, AVFoundation at zero
   tolerance) and OCR'd inside the bench window must first show the value within **−50…+400 ms** of the event.
   Offline, `RecordingTests` writes synthetic frames at known times and checks each offset shows the right
   frame.

**Alternatives considered.** `SCRecordingOutput` (macOS 15+) writes the file for us but gives no per-frame
timestamps to tie the video to the wall clock, and can't blank frames. Recording only the target window (like
T4) captures less but loses the overlays and breaks when a run switches apps; the user chose the display.
Re-encoding a blurred version of secure-input frames: dropping them is simpler and leaks nothing.

**Consequences.** One more IPC pair (fixtures + generated types on both sides). The app needs Screen Recording
(already asked for T4) to record; without it runs are simply not recorded. Recordings take disk space (about
4 MB/min at 1920 px, 10 fps in the S16 runs; see PHASE_7) and are pruned after 14 days.
