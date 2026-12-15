# ADR-0028: Voice latency (speed plan S24) — key-up acknowledged in the app, three voice clocks, replies spoken after the result

**Context.** SPEED_PLAN §4.7 and §2 (T_ack ≤ 150 ms p95 from push-to-talk release; STT final after release: target
from measurement; WER no worse). The user chose (P5) to keep Sarvam and skip on-device STT. Before S24: key-up already
ended the speech (manual endpointing: `speech_end` + `flush`, no silence wait, ADR-0009) and the STT session opened at
key-down; but nothing visible or audible happened on key-up until the final transcript (the "heard" earcon came from
the brain after it), and no clock measured a spoken command end to end.

**Decisions.**
1. **Key-up is acknowledged in the app, at once.** On a push-to-talk release (not a cancelled tap) the app plays the
   "heard" earcon from a player prepared beforehand and the face shows "thinking" (Pulse planning), before telling the
   brain. The time this took is sent with `ptt_end` (`ack_ms=` in its detail). The brain's own "heard" after the
   transcript is not played again (within 15 s of a local one). Injected utterances (`VOXOS_VOICE_INJECT`) go through
   the same code, so evals measure it.
2. **Three voice clocks per spoken command**, from key-up as the brain received it: `ack_after_release` (the app's own
   measure), `stt_final_after_release` (Sarvam's final transcript), `done_after_release` (the task verified done); plus
   `connect_ms` (opening the STT session at key-down). They go into the task result's latency stages and the log.
3. **A fast command is over when it is verified.** Its spoken reply (Sarvam TTS, a cloud call) is made in the
   background (`TaskRunner._speech`, drained with the shadow answers), not before the result: measured, it was ~300 ms
   of every voice T_done (SPEED_PLAN §4.5 "speak in parallel"). The spoken answer itself (e.g. a math result) still
   arrives after the TTS call.
4. **STT punctuation is not part of a command.** Sarvam ends sentences with "." / "?" / "।": the adapter grammar strips
   them (the clause grammar already did); Sarvam's spellings of a spoken "Wi-Fi" ("WI5") are pane names.
5. **No warm STT socket (for now).** Opening the session at key-down takes p50 ~100–200 ms and overlaps the speech, so
   it delays the transcript only for utterances shorter than the connection time; frames are buffered meanwhile. A
   pre-opened socket would add idle connections to Sarvam for no measured gain. Revisit if short commands show it.
6. **Not done in S24:** T0 on partials + background pre-launch of a named app (SPEED_PLAN §4.7, behind a flag): the
   transcript arrives ~100 ms after key-up, so there is little left to win; on-device STT (user: skip).

**Measurement.** `voxos-eval voice-latency` (Sarvam TTS speaks fast-path phrases once; the real app plays them as
push-to-talk; warm = one app + brain with `VOXOS_VOICE_INJECT_LIST` + SIGUSR2, cold = a new one per utterance). The
ack is measured from the release reaching the app's code: the Carbon hotkey delivery and the audio hardware's output
latency are not included (no physical rig).
