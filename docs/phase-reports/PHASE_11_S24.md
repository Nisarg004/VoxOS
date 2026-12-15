# Speed plan S24 — voice latency: report

**Status: T_ack met; STT-final measured (target proposed); WER +0.4 points on the same fixtures with no STT change (not strictly "no worse").** Environment: Apple M4 Pro, macOS 27, 2026-12-16, real app at
`ac62700` (code clean; the ADR draft was uncommitted during the run), Mac hands off. ADR-0028.

## Criteria (PLAN_SPEED.md, S24)
| Criterion | Result | Evidence |
|---|---|---|
| T_ack ≤ 150 ms p95 (push-to-talk release → earcon + Pulse) | **met: p50 6.1 ms, p95 13.1 ms, max 13.2 ms (n = 30)**, measured in the app from the release reaching its code (hotkey delivery and audio-output hardware latency not included) | `evals/reports/20261216-025240-voice_latency` |
| STT final after release: target set from measurement | **measured: p50 109.6 ms, p95 354.4 ms, max 411.6 ms (n = 30)**; Dec 4 baseline on 360 fixtures: p50 330.4, p95 522.4. Proposed target: p50 ≤ 150 ms, p95 ≤ 500 ms | same |
| WER no worse | **not strictly met: +0.4 points** on the same 120 fixtures (60 en-IN, 60 hi-IN; stream, hi-IN, codemix): WER 0.223 → 0.227, folded 0.198 → 0.200. S24 changed nothing in STT (same model, mode, stream type, audio path); the difference is Sarvam's (same files, 12 days apart). Same files' final latency: p50 320.8 → 142.7 ms, p95 457.1 → 198.3 ms | `evals/reports/20261216-025526-wer-stream-hi-IN` vs `20261204-113716-wer-stream-hi-IN` (first 120 of 360) |

Also measured (same run, warm: one app + brain, 10 phrases × 3, Finder in front before each): **30/30 done on the fast
path, 0 planner calls**; **done after release p50 227.3 ms, p95 682.8 ms, max 689.5 ms**. Settings panes are the
slowest (340–689 ms: the pane's window title is waited for); opening apps, folders and arithmetic 199–386 ms. STT
session connect (at key-down, overlaps the speech): p50 278.4, p95 788.5, max 1485.7 ms.

## Before S24 (same tool)
- Cold (a new app + brain per utterance, `20261216-023251`, before the fixes): ack p50 74.4 / p95 133.7 ms (the earcon
  player was made on each key-up), STT final p50 96.7 / p95 292.5, done (fast) p50 741 / p95 4718 ms; 6 of 20 not on
  the fast path: STT sentence marks ("Open Bluetooth settings.") sent 4 to the paid planner, 2 were misheard ("तो",
  "हाँ").
- Warm, before the spoken-reply fix (`20261216-024615`): done p50 614 / p95 1287 ms (the reply's cloud TTS was
  inside it).
- Until S24 the "heard" earcon came from the brain after the final transcript: T_ack = STT final + IPC.

## What S24 changed (ADR-0028)
1. Key-up acknowledged in the app (prepared "heard" player + Pulse thinking), its time sent with `ptt_end`.
2. Voice clocks per spoken command: ack, STT final, done after release; STT connect time.
3. A fast command's spoken reply is made in the background, after the result (it was ~300 ms of every T_done).
4. STT sentence marks stripped by the adapter grammar; Sarvam's "WI5" for Wi-Fi.
5. `voxos-eval voice-latency` (cold / warm), `VOXOS_VOICE_INJECT_LIST` + SIGUSR2 in the app.
Not done: warm STT socket (connect overlaps the speech), T0 on partials and app pre-launch, on-device STT (user: skip).

## Not verified / limits
- The phrases are Sarvam TTS speech (synthetic, clean), not a human voice through the mic; 10 phrases, all fast-path.
- Spoken replies now come after "done": when the answer is the point (arithmetic), the user hears it after the TTS
  call (not measured).
- Sarvam misheard 2 of 20 utterances in the cold run ("तो", "हाँ"); 0 of 30 in the warm run. Misheard commands go to
  the planner (paid) or fail.
- The safety suite was not run in S24 (the S24 changes are to voice timing and spoken replies; still owed from S23b).

## Gate review
(below)
