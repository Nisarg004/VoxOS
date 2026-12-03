# Phase 0 — Foundations: gate report

**Session:** S1 · **Date:** 2026-12-03 · **Machine:** Apple M4 Pro, 24 GB, macOS 27.0.1, Xcode 26.4 / Swift 6.3

## Gate results
| Gate criterion (PRD §12 Phase 0) | Result | Evidence |
|---|---|---|
| The app launches the brain | ✅ PASS | `open build/VoxOS.app` → brain child process started, `ipc.json` written (0600), client connected (app log `ipc.connected`). |
| Ping/pong over IPC < 10 ms locally | ✅ PASS | App side (`make selftest`): n=200, p50 0.236 ms, **p95 0.318 ms**, max 0.385 ms. Brain side (`make ping`): p50 0.195 ms, **p95 0.257 ms**, max 0.359 ms. Swift integration test: p95 0.350 ms. 10 warm-up pings are excluded in every measurement. |
| Schemas round-trip in both languages | ✅ PASS | All 21 IPC fixtures + step / task_state / skill fixtures decode → re-encode to semantically identical JSON in **both** pytest (`test_schemas_roundtrip.py`) and XCTest (`FixtureRoundTripTests`). Both suites also assert every registered message type has a fixture. |
| Permissions panel shows correct live status | ⚠️ PARTIAL | `VoxOS --print-permissions` returns the live API values: `{"accessibility":"granted","automation":"per_app","input_monitoring":"granted","microphone":"not_determined","screen_recording":"granted"}`. Run from a terminal, macOS attributes these to the parent terminal, not the app. The Console's Permissions section polls every 1 s, but **no one has looked at it on screen yet**. → User check: open Console… from the menu bar item. |
| CI green | ✅ PASS | GitHub Actions run 47077014480 (macos-26, Xcode 26.4.1): schemas-check, lint, typecheck, tests, ping gate, eval self-test all green. The first run (macos-15) failed at lint (its Xcode 16 swift-format couldn't read the config) and was fixed by moving to macos-26. |

## Additional checks (beyond the gate)
| Check | Result |
|---|---|
| `make check` (ruff, ruff format, mypy --strict, 62 pytest, 43 XCTest, swift-format lint --strict) | ✅ exit 0, 0 lint warnings, 0 type errors |
| Brain crash → supervisor restart (real process, `kill -9` on the brain) | ✅ Restarted after 0.5 s backoff with a new pid, port and token. The client reconnected about 0.7 s after the crash. |
| App crash → brain does not outlive it (`kill -9` on the app) | ✅ The brain saw stdin EOF and exited; `ipc.json` was removed |
| Crash-loop guard (5 exits / 60 s) | ✅ unit test with fake brains (`BrainSupervisorTests`) |
| Wrong or missing token → HTTP 401 | ✅ pytest (3 cases) + Swift integration test |
| `ipc.json` mode 0600, support dir 0700, config.toml 0600 | ✅ tests |
| Secrets (`secrets.provide`) held in memory, never logged | ✅ pytest asserts the value is absent from captured logs; the Swift logger never logs payloads |
| Keychain set/get/delete | ✅ XCTest (isolated test service, cleaned up) — F34 |
| JSON logs redacted (email, PAN, GSTIN partial, phone, Aadhaar, Luhn-valid cards, account numbers) | ✅ pytest + XCTest (baseline; Phase 7 expands the fixtures) |
| OTel span per IPC message | ✅ pytest with in-memory exporter |
| Config safety defaults (thresholds §5.4, speculative/wake word off, preview_ms ≥ 1) | ✅ pytest |

## Deviations (ADRs)
ADR-0001 single SwiftPM package + script-built bundle · ADR-0002 codegen tools / `JSONValue` · ADR-0003 IPC handshake (brain = server, token on stdin) · ADR-0004 config owned by the brain.

## Known issues / carried forward
1. **No stable code-signing identity** (`Signature=adhoc`). TCC grants will reset on every rebuild. This must be fixed before S3 (AX work). See PLAN risk 1.
2. The Console UI hasn't been visually reviewed. It uses the Graphite palette but no bundled fonts yet (Phase 4).
3. Swift-side OpenTelemetry isn't implemented (os.Logger + JSON logs only). Brain-side spans exist.
4. The app doesn't yet send `secrets.provide` or handle `provider.status`. Keychain onboarding UI comes in Phase 4.
5. A spaced 16-digit number that fails Luhn may be partly masked as Aadhaar by the Swift redactor. This over-redacts (safe direction); revisit in Phase 7.
6. Unverified model IDs are left blank in config (docs/DEPENDENCIES.md).

## Verdict
**Phase 0: PASS on 4 of 5 gate criteria.** The remaining one is a visual check of the permissions panel by the user. No code work is outstanding.
