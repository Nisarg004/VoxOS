# M2: Any model, optional Laya: report

**Status: built, gate pending (paid runs).** Environment: Apple M4 Pro, macOS 27, 2026-12-18. ADR-0033.

## Gate (MIGRATE.md §6, M2)
| Criterion | Result | Evidence |
|---|---|---|
| default model: safety 100 % | **pending (paid)**: no bake-off has run; the default is still Sonnet 5.5 | `scripts/bakeoff.sh` |
| accuracy ≥ Sonnet baseline − 2 pt | **pending (paid)** | — |
| cost per task and latency measured | **pending (paid)**; 251 agent runs per model in the planned suites | `scripts/bakeoff.sh` (prints the plan) |
| brain env without `laya` passes `make check` | **pass** for the brain's part: 759 passed, 28 skipped, `mypy --strict` clean, in an environment with no laya, torch or numpy | commands below |

## Tests (free)
- With Laya: brain 763 passed, 24 skipped; runner 63 passed; Swift, bench and lint steps all passed.
- Without Laya: `UV_PROJECT_ENVIRONMENT=<dir> uv sync --extra mcp`, then `<dir>/bin/python -m pytest -q` and
  `-m mypy voxos_brain tests` in `brain/`.
- The steps of `make check` were run at the same time, with the brain tests split in three by file.
- Live, free: OpenRouter's public model list (473 entries) parsed.

## Found on the way
- **Recordings shown as tampered with (fixed, `b5e1f28`).** The audit log redacted digits that looked like phone
  numbers inside VoxOS's own SHA-256 digests (5.6 % of 20,000 random digests) and run ids. One batch test failed in
  about 1 run in 20 for this reason; after the fix, 240 of 240 passed. Records already damaged are still matched.
- Type checking without Laya failed on numpy (would have failed in CI): fixed.

## Not verified
- The app's real Keychain hand-over in the running app (unit-tested on both sides only).
- Agent runs without Laya: safety, accuracy, and the cost of the extra second-opinion calls.

## Not done / carried forward
- Direct Anthropic / OpenAI / Gemini keys; a model picker in the app; Laya as a download from Settings (M7).
