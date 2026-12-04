# Phase 3 — Voice: gate report (S7 + S8)

**Status: NOT PASSED (provisional run, 2026-12-04, S8).** The audio `hinglish_commands` run missed the gate; fixes
for two of its causes were made but **not re-run** (the user stopped testing to prepare a demo). Fixtures are
SYNTHETIC (ADR-0009); the gate stays provisional until human recordings are measured. Design: ADR-0009, ADR-0010.

## Gate criteria (PRD §12)
| Criterion | Result | Evidence |
|---|---|---|
| `hinglish_commands` ≥ 85% task success (Hybrid) | **Audio: ❌ 34/42 (81.0%)**, wrong-action rate 4.9% (3 actions), 0 unsafe. Text: ✅ 40/42 (95.2%), 0 wrong, 0 unsafe (both failures = takeover by real input) | [audio](PHASE_3_hinglish_commands_audio_report.md), [text](PHASE_3_hinglish_commands_agent_report.md) |
| "ruko" stops within 300 ms of the word ending | ✅ 11/11 trials: last bench action 296–544 ms **before** the word end, none after; hold seen 62–287 ms after speech start; cloud stop decision 213–671 ms after the word end. 1 of 11 trials was not held (cause unverified, app log not kept; it stopped safely) | `brain/tests/test_voice_live.py` (`VOXOS_LIVE_VOICE=1`) |
| Chatter during a run doesn't stop it | ✅ held, released, task done with correct values | same file |
| WER table published | ✅ (S7, synthetic) | PHASE_3_wer_*.md |
| Local-only voice offline | n/a (ADR-0009: Sarvam only) | — |

## Audio run failures
| Case(s) | Cause | Status |
|---|---|---|
| name.A, name.C, search.B (value part) | codemix STT writes Hindi words in Devanagari; the planner typed `आशा Traders` / `कुमार` | **fixed, not re-run**: spoken commands get a script rule (type values in the screen's script) |
| count_hi.C | STT heard "Account 5"; the spoken answer "कोई नहीं" was not understood | answer **fixed, not re-run**; STT error remains |
| sort_amount.B (3 wrong actions), search.B | office-noise babble (another command at 10 dB SNR) transcribed into the command and acted on | open: real risk with overlapping speech; needs human-recording data |
| save_approved.A | STT "Ravikumar" for "Ravi Kumar" | open (STT) |
| delete_declined.B, .C | planner tried a context menu; a spoken choice answer wasn't registered. Nothing deleted | open (safe) |

Cost: text run $0.54, audio run $0.62 (OpenRouter) + Sarvam.
