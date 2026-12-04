# ADR-0010: Hands-free voice during runs — local VAD hold + Sarvam words; spoken answers; read-back

- **Status:** Accepted (S8, 2026-12-04)
- **Deciders:** the user (chose "VAD hold + Sarvam words" over push-to-talk only and over an Apple on-device spotter), Claude (implementation)

## Context
PRD §6.3 asks for control phrases "matched locally" that are "always active during a run", and the Phase 3 gate asks
that "ruko" stop a run within 300 ms of the word ending. ADR-0009 made speech-to-text Sarvam only (no local STT);
Sarvam's final transcript arrives 130–490 ms after speech ends, so cloud words alone can't meet 300 ms reliably.

## Decision
1. **Listening is brain-controlled and scoped.** New `voice.listen` (brain → app): `run` while a task runs,
   `answer` while a confirm/choice/handoff waits for a spoken answer, `off` otherwise. The mic is never on between
   tasks (push-to-talk still is the way to give a command). Config: `voice.hands_free_during_runs`,
   `voice.hands_free_answers` (both on), `voice.hands_free_max_utterance_ms` (8 s).
2. **Speech holds the run locally, the words decide.** The app segments mic audio with its energy VAD
   (`SpeechSegmenter`, 300 ms pre-roll). In `run` mode, speech start puts the guard on **hold** on the audio thread
   (`GuardState.startHold`): the next `act.execute` waits; an action already in flight finishes. The segment goes to
   Sarvam (realtime, manual endpointing at the VAD's end). Verdict (`voice.hold`, brain → app): **pause** for a
   stop/pause phrase (also on partials) — the guard trips (reason `voice`) and the task stops/pauses; **release** for
   anything else (chatter) — the held action proceeds; **pause** when the speech couldn't be transcribed (it might
   have been "ruko"). A hold with no verdict becomes a pause after 6 s. Hands-free speech never starts a task.
3. **"Stops within 300 ms of the word ending"** is measured as: no bench event later than 300 ms after the word ends
   (the hold engages ~0.1 s after speech starts, so the last action is before the word ends). The cloud decision
   (pause/cancel) lands later (median ≈ 0.45 s after the word end) — it decides *what* happens, not *whether* the
   next action waits.
4. **VoxOS doesn't hear itself:** listening is muted while it speaks (and 250 ms after), and for 600 ms after an
   earcon. Consequence: hands-free barge-in on VoxOS's own speech is not supported (push-to-talk and Esc still
   barge in at once).
5. **Spoken answers** (`voice/answers.py`): confirm = yes/no ("haan", "nahi", "theek hai"…), contradictions
   ("haan nahi") and unclear words never count as yes (one spoken re-prompt; the timeout cancels); choice =
   ordinals ("pehla", "doosra wala", "second", "2"), "nahi, dusra wala" = the second option, or the option's label;
   "koi nahi"/"ruko" cancel; handoff = "ho gaya / done". Push-to-talk answers work the same way. "do" is not an
   ordinal (Hindi "kar do").
6. **Read-back (§6.4, `voice/readback.py`)**: confirmations speak the title plus the key values — for an entry step
   its value; for a submit/delete step the values this task entered (kept in the checkpoint) — amounts digit by
   digit with the currency, GSTIN 2-10-3, PAN 5-4-1, phones 5-5, long digit runs in 4s, card/account placeholders as
   "saved card/account".
7. **Evals:** `audio` executor (case clip → L0 loop → Sarvam → task; trust moments answered by spoken clips through
   hands-free listening). The app runs with `VOXOS_MIC=off`: evals never record the room. Live tests inject audio
   into the app's hands-free path with `VOXOS_HANDSFREE_INJECT` + SIGUSR1.

## Consequences
- During a run the mic is open and speech segments go to Sarvam (≈ ₹0.49/min of speech). Office chatter causes short
  hesitations (one action waits ≈ the utterance + ~0.5 s), never wrong actions.
- The VAD is energy-based; a model VAD (Silero-class, PRD §6.1) would cut false holds in noisy offices. Revisit with
  human recordings.
- The hands-free *decision* still needs the network; offline, a held run pauses (safe direction).
