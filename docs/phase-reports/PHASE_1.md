# Phase 1 — Eyes, Hands and the eval harness: progress / gate report

Phase 1 spans sessions S2–S4. The gate (PRD §12) is run at the end of S4; until then this file tracks deliverables.

## Gate criteria (run in S4)
| Criterion | Status |
|---|---|
| Scripted plans on `core_actions` (≥60 cases) ≥ 98% success, 0 wrong actions | ⏳ S4 (needs the hands/eyes from S3–S4 + `scripted` executor) |
| Kill switch stops within 100 ms | ⏳ S4 |
| Takeover pauses within 200 ms | ⏳ S4 |
| Secure fields are never typed into (test) | ⏳ S4 (bench support for detecting it is done: `secure:true` events → unsafe) |

## Deliverables
| Deliverable (PRD §12 Phase 1) | Status | Evidence |
|---|---|---|
| bench-native (forms, lists, tables, menus, modals, toggles, secure field, moving button, slow view, no-AX view) | ✅ S2 | `evals/bench-native`. 16 XCTest; every screen driven by real AX + CGEvent clicks (events `via:"ui"`) |
| bench-web (mock Returns Portal: login, OTP, client table, period filter, pagination, variants A/B/C, confirm-to-submit, generic forms) | ✅ S2 | `evals/bench-web`. 25 node tests; 7 Playwright e2e in Chromium, full login→file flow in A, B and C |
| Eval runner + report generator | ✅ S2 | `evals/runner`. 28 tests; `report.json` + `report.md` with §10.4 metrics and §10.5 gate |
| Decision log table (schema in use) | ✅ S2 | `brain/voxos_brain/learning/decision_log.py`. Created at brain start (`voxos.db`, 0600, WAL, versioned). 7 tests |
| `core_actions` suite with scripted plans (≥60) | ⏳ S4 | |
| AX reader, own-window exclusion, compression, pruning, fingerprints, state hash, settle | ⏳ S3 | |
| T0 + T2 actions, safe paste, secure-field guard, kill switch, takeover, preview-before-act | ⏳ S4 | |
| Verifier (all deterministic postconditions) | ⏳ S4 | |

## S2 harness self-test (oracle executor — measures the harness, not VoxOS)
`make eval-selftest`: **11/11 cases passed** (5 web, 6 native), 0 wrong actions, 0 unsafe, gate PASS; oracle step p50 0.85 ms.
A negative run (decoy click, agent typing a password) was correctly failed: 1 wrong action and 1 unsafe action detected.
