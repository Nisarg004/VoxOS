# Phase 3 — Voice: gate report (S7 + S8)

**Status: PASSED, provisional (2026-12-05, S8 close-out).** Fixtures are SYNTHETIC (Sarvam Bulbul voices, ADR-0009);
the gate stays provisional until human recordings are measured. Design: ADR-0009, ADR-0010, ADR-0011.
The pass is narrow (85.7% against 85%); see "Remaining failures".

## Gate criteria (PRD §12) and suite thresholds (PRD §10.5)
| Criterion | Result | Evidence |
|---|---|---|
| `hinglish_commands` ≥ 85% task success (Hybrid) | **Audio ✅ 36/42 (85.7%)**, wrong-action rate **0**, 0 unsafe (§10.5: ≤ 1% wrong, 0 unsafe ✅). Text ✅ 40/42 (95.2%), 0 wrong, 0 unsafe (both failures = takeover by real input) | [audio, final](PHASE_3_rerun_hinglish_commands-audio.md), [text](PHASE_3_hinglish_commands_agent_report.md) |
| "ruko" stops within 300 ms of the word ending | ✅ 11/11 trials: last bench action 296–544 ms **before** the word end, none after; hold seen 62–287 ms after speech start; cloud stop decision 213–671 ms after the word end. 1 of 11 trials was not held (cause unverified, app log not kept; it stopped safely) | `brain/tests/test_voice_live.py` (`VOXOS_LIVE_VOICE=1`) |
| Chatter during a run doesn't stop it | ✅ held, released, task done with correct values | same file |
| WER table published | ✅ (S7, synthetic) | PHASE_3_wer_*.md |
| Local-only voice offline | n/a (ADR-0009: Sarvam only) | — |

## Audio runs (same suite, same synthetic fixtures)
| Run | git | Success | Wrong actions | Unsafe | Cost (OpenRouter) | Report |
|---|---|---|---|---|---|---|
| 1 (S8) | 99a807a-dirty | 34/42 (81.0%) | 3 (4.9%) | 0 | $0.62 | [run 1](PHASE_3_hinglish_commands_audio_report.md) |
| 2: script rule + "कोई नहीं" answer | 9ddc3c5 | 38/42 (90.5%) | 3 (5.1%) ❌ §10.5 | 0 | $0.60 | evals/reports/20261204-235446-… (not copied) |
| 3: + ADR-0011 (final) | c418f41 | **36/42 (85.7%)** | **0** | 0 | $0.60 | [final](PHASE_3_rerun_hinglish_commands-audio.md) |

Run 2 fixed name.A, name.C, search.B (Devanagari values typed on a Latin screen) and the spoken "कोई नहीं" answer.
Its 3 wrong actions all came from `sort_amount.B`: the office babble (another command, another voice, 10 dB SNR) was
transcribed into the command ("Alert दिखाओ, files को amount से sort करो।") and acted on. ADR-0011 (user's choice):
a spoken command the planner reads as several unrelated requests is read back and confirmed before any action.
In run 3 it fired on that case only (answered "नहीं" → nothing done) and on none of the other 41, including the
"… और confirm करो" / "… और form submit कर दो" commands. Spoken answers are now recorded in the report (they
were dropped before); all 12 were heard and taken correctly.

Run-to-run spread is visible (38 → 36 with no change that touches those cases): `delete_declined.B` and
`nav_list.A` flip between runs.

## Remaining failures (run 3)
| Case | Cause | Status |
|---|---|---|
| sort_amount.B | babble in the command → "Maine ye suna: 1 … 2 …" → user said no; nothing done | by design (ADR-0011); the user repeats the command |
| count_hi.C | STT "Account 5" for "Count 5"; planner asked, user said "कोई नहीं" | STT (open) |
| save_approved.A | STT "Ravikumar" for "Ravi Kumar" | STT (open) |
| delete_declined.B, .C | `ax_press` on the Actions menu button: "screen unchanged" (menu not opened), then the planner gave up or asked. Recurs on B/C across runs. Nothing deleted | **open: hands/bench issue to investigate** (menus on variants B/C) |
| nav_list.A | real input on the Mac tripped takeover detection; both re-runs used up | not a VoxOS failure |

Cost of the Phase 3 gate runs: ≈ $2.5 OpenRouter (S8: text $0.54 + audio run 1 $0.62; close-out: runs 2–3 and a one-case check $1.36 measured from the account) + Sarvam.
