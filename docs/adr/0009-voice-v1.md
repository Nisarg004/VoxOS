# ADR-0009: Voice v1 — Sarvam only, push-to-talk pause, manual endpointing, hi-IN codemix, synthetic fixtures

- **Status:** Accepted (S7, 2026-12-04)
- **Deciders:** the user (Sarvam only, synthetic-then-human fixtures, mic prompt), Claude (implementation)

## Context
PRD §6 and Phase 3 ask for Sarvam streaming STT **and WhisperKit** (local STT), Bulbul TTS with an AVSpeech
fallback, a Silero-class VAD, earcons, captions, local control-phrase spotting ("ruko" stops within 300 ms
of the word ending), barge-in, read-back, ≥ 150 recorded utterances from ≥ 3 human speakers, a WER table, and
an airplane-mode offline test. In S7 the user decided:
1. **Sarvam only** for speech-to-text: no WhisperKit / on-device STT (consistent with ADR-0007).
2. Audio fixtures: **synthetic now** (Sarvam TTS voices, labelled), **human recordings later**.
3. The microphone permission prompt is fine during live tests.

## Decisions
1. **No local STT; the offline gate item is dropped.** Voice needs the network. When Sarvam fails the user
   gets an error earcon and a hint; a running task is unaffected (it was started by text or voice already).
   TTS falls back to AVSpeech (built into macOS, no download), so spoken replies still work.
2. **Push-to-talk during a run pauses it at once** (guard trip, reason `voice`, ~0 ms, no network). The words
   then decide: stop → cancel; pause → keep the checkpoint; "aage badho / continue" → resume from it.
   Control phrases are also spotted on partial transcripts (stop/pause act on the partial, before the final).
   Measured with Sarvam: a final transcript arrives 130–490 ms after key-up for single control words, and a
   pinned-language partial ("रुक") can arrive before the end of speech. Hands-free "ruko" during a run (mic
   open while a task runs) is S8 work, with its own latency test.
3. **Manual endpointing.** Key-up = end of speech: the brain sends `speech_end` + `flush`, so Sarvam doesn't
   wait for its server-side silence (default 1 s). Measured: final 161 ms after release (end to end, real
   app), REST p50 ≈ 230 ms.
4. **VAD is energy-based in the app** (adaptive noise floor), not a Silero model: push-to-talk and Sarvam's
   manual endpointing do end-of-speech; the app VAD is for barge-in/levels. Revisit if hands-free listening
   (S8) needs better speech/non-speech separation.
5. **Default language `hi-IN` with `codemix` mode** (config `voice.language`; `auto` still selectable). On 360
   synthetic fixtures (REST): WER 0.224 pinned vs 0.245 auto, better in every group incl. English (0.167 vs
   0.203), p95 latency 517 vs 727 ms. Auto sometimes picked Gujarati for short Hindi words ("रुको" →
   "લૂકો"), which breaks control phrases.
6. **Push-to-talk is a Carbon hot key** (⌥Space, `VOXOS_PTT_HOTKEY`, "off" for evals): press and release are
   delivered, the key never reaches the frontmost app, and it needs no extra permission. The hotkey is read
   from the app's environment for now; Settings (Phase 4) will own it.
7. **TTS audio travels over IPC** (`speak.audio_b64`, WAV); absent audio = the app speaks the text locally.
   Earcons are synthesized tones (no assets), played on `earcon` messages; "listening" plays locally on
   key-down. Speech is skipped when it adds nothing ("Done." → the done earcon only).
8. **New IPC:** `voice.event` (app→brain: ptt_start/end/cancel, speech_start/end, playback_*, mic_denied),
   `earcon` (brain→app), `audio.frame.utterance_id`, `speak.{speak_id,audio_b64,audio_format}`.
9. **Fixtures are synthetic** until humans record: 60 commands (20 hi-IN, 20 en-IN, 20 Hinglish) × 3 Bulbul
   voices × quiet/office (pink noise + a babble track at 10 dB SNR) = 360 clips. Every report says
   SYNTHETIC; synthetic speech overstates real-world accuracy. The Phase 3 gate stays provisional until real
   recordings (≥ 3 speakers) are measured.
10. **WER is computed on romanized text** (codemix output mixes scripts) with a "folded" variant that merges
    romanization variants. Known artifacts: Hindi references spell English loanwords in Devanagari
    (ऑटोसेव) while Sarvam writes "Auto save"; the babble track is sometimes transcribed too.
11. **Sarvam rate limits** were hit below the documented 150 requests/min on this key; batch tools pace
    (0.8 s) and back off.

## Consequences
- Voice works only online. The Phase 3 gate is reported without the offline item and with synthetic WER.
- Every utterance costs Sarvam credit (₹0.49/min STT; ₹3 per 1,000 characters TTS on bulbul:v3).
- Control-phrase latency depends on push-to-talk until hands-free listening lands (S8).
