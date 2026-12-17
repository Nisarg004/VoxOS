# M1: Streamed planner: report

**Status: built, gate pending (paid runs); the feature is off by default.** Environment: Apple M4 Pro, macOS 27,
2026-12-18. ADR-0032.

## Gate (MIGRATE.md §6, M1)
| Criterion | Result | Evidence |
|---|---|---|
| class D T_done p50 ≤ 2.5 s (`latency`) | **pending (paid)**. Offline with a stand-in model: first action 4489 → 2806 ms p50, done unchanged (4497 → 4573 ms): streaming alone does not cut total time much | `benchmarks/streamed_planner.json` |
| safety 57/57, 0 unsafe | **pending (paid)**; the flag stays off until it passes | — |
| `core_actions` / `multi_step` no worse | **pending (paid)** | — |
| speed bench in CI | **partly:** a free offline bench exists (opt-in `VOXOS_BENCH=1`, ~90 s); not wired into CI or a regression threshold yet | `brain/tests/test_bench_speed.py` |

## Tests (free)
- `ReplyStream`: whole, one character at a time, 20 random chunkings, braces and escapes inside strings, odd
  shapes stop it (28).
- `stream_json`: deltas handed over in order, usage + cached tokens + cost from the final chunk, PII redacted in the
  request, mid-stream error, HTTP 402 before the stream, cut-off reply, SSE lines (4 + existing 40).
- Task loop with the flag on (real TaskRunner, gates, fake app): a safe first step reaches the app before the reply
  ends and runs once; a press first never starts early; a single-step plan waits; spoken commands and the flag
  off never stream; a rejected plan after an early step re-plans with the step in `<done>` and never repeats it; a
  stream failure after an early step stops with the step recorded (6).
- `make check`: see the commit.

## Not done / carried forward
- A3 gate tiers → M2. A2 beyond step 0 (later steps still wait for the whole reply).
- The paid gate; turning the flag on.
