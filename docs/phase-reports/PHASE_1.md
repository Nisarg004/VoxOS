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
| AX reader, own-window exclusion, compression, pruning, fingerprints, state hash, settle | ✅ S3 | `apps/mac/Packages/VoxEyes` (ADR-0005). 28 unit tests + 14 live tests on bench-native + brain↔app IPC e2e (see below) |
| Electron/Chromium unlock | ✅ S3 (code + unit tests); ⚠️ not yet exercised live | `AppUnlocker`: `AXManualAccessibility` (Electron, detected by `Electron Framework.framework`; matches 8 installed apps) / `AXEnhancedUserInterface` (Chromium bundle ids). Not run against a live Electron/Chrome app yet: it switches that app into accessibility mode, so it waits for the user's OK |
| `perceive.request` / `perceive.result` end to end | ✅ S3 | Brain `perceive()` → `BrainServer.request` → `VoxOS --attach-brain` (signed "VoxOS Dev") → bench-native |
| T0 + T2 actions, safe paste, secure-field guard, kill switch, takeover, preview-before-act | ⏳ S4 | |
| Verifier (all deterministic postconditions) | ⏳ S4 | |

## S2 harness self-test (oracle executor — measures the harness, not VoxOS)
`make eval-selftest`: **11/11 cases passed** (5 web, 6 native), 0 wrong actions, 0 unsafe, gate PASS; oracle step p50 0.85 ms.
A negative run (decoy click, agent typing a password) was correctly failed: 1 wrong action and 1 unsafe action detected.

## S3 perception results (bench-native, measured 2026-12-03, M4 Pro, macOS 27.0.1)
`make test-perception`: **14/14 live Swift tests + 1 live IPC e2e test passed**; `make check` green (live tests skipped there).

| Check | Result |
|---|---|
| Goal "click Save" → `form_save` ranked first | ✅ variants A, B ("Save changes"), C ("Submit form"); identifier stable, path differs per variant (`…/AXGroup[1]/AXButton[0]`, `…/AXGroup[1]/AXButton[1]`, `…/AXGroup[2]/AXButton[0]`) |
| Secure field: no value, `value_redacted: true`, secret absent from the whole JSON | ✅ (after the oracle typed a password) |
| State hash: identical state → same hash; value change → new hash; untouched element keeps its subtree hash | ✅ |
| List rows carry their text + identifier (`list_row_1` = "Tanmay Exports") | ✅ |
| Spatial hint "left" → sidebar rows first | ✅ |
| No-label (Canvas) screen exposes no `nolabel_*` candidates (→ T4 later), tree not empty | ✅ |
| Region scope returns only elements inside the region | ✅ |
| Text-bearing only when asked (`include_text_bearing`) | ✅ |
| Settle, idle UI | quiet after ~150 ms |
| Settle, navigation fired 60 ms into the wait | quiet after 262 ms, 3 AX notifications observed |
| Own app / not-running app | refused: `perceive.own_app`, `perceive.app_not_running` |
| Perception latency, in-process (table screen, 20 runs) | p50 47.4 ms, p95 57.0 ms, max 84.5 ms |
| Perception over IPC, brain → app → brain (table screen, 30 runs) | p50 48.5 ms, p95 52.2 ms, max 67.2 ms |
| Form screen walk | 62 AX nodes read, 62 visible, 23 eligible, 96 ms (first read after reset) |
