# Session log

Read this first in every session (CLAUDE.md → Session workflow). Newest entry at the bottom. The plan is in [../PLAN.md](../PLAN.md).

## Current state
- **Last completed:** S3 (Phase 1b, perception). Progress: [../phase-reports/PHASE_1.md](../phase-reports/PHASE_1.md)
- **Next:** S4 = Phase 1c: T0 + T2 actions (use `PerceptionResponder.last` handles + per-candidate subtree hashes for the freshness check), safe paste, secure-field guard, preview-before-act, kill switch, takeover detection, rate limit; verifier with all deterministic postconditions; `scripted` executor; `core_actions` (≥60) → **Phase 1 gate**.
- **Signing:** done. Self-signed "VoxOS Dev" identity, picked up automatically by `make app`.
- **CI:** last green run 47077014480 (S2). S3 not pushed yet; the `.swift-format` key added for swift-format 6.4 still has to be confirmed on CI's Xcode 26.4.1.
- **Open user questions:** PLAN.md Q1, Q3, Q4. OK to run the unlock live against an Electron app / Chrome?

---

## S1 — 2026-12-03 — Phase 0 Foundations
**Done**
- Repo initialised. PRD moved `mainplan.md` → `docs/PRD.md`. CLAUDE.md, PLAN.md, DEPENDENCIES.md, IPC.md, ADR 0001–0004.
- `shared/schemas/`: envelope, common, step, task_state, skill, 20 IPC payload schemas. `shared/ipc_types.json` registry (21 types). `shared/fixtures/` (one per type + 3 core).
- `scripts/gen_schemas.py`: datamodel-codegen (Python) + quicktype 26.0.0 (Swift), post-processed to use `JSONValue`, plus registries for both languages.
- Brain (`brain/voxos_brain`): IPC server (token auth, 0600 `ipc.json`, READY line, stdin-EOF shutdown, SIGTERM), codec with per-type validation, client + `ping` CLI, config.toml (Pydantic, strict), JSON logging with redaction, OTel spans. 62 tests.
- App (`apps/mac`, built by a subagent, integrated and re-verified by me): VoxCore (JSONValue, Envelope helpers, IPCClient actor, BrainSupervisor actor, Keychain, Log + Redactor, SupportPaths), VoxGuard (PermissionsChecker), VoxFace (menu bar StatusItem, Console with Brain + Permissions), `VoxOS` executable with `--print-permissions` / `--selftest-ipc`. `scripts/build_app.sh`. 43 tests.
- Makefile, GitHub Actions CI (macos-15).

**Results:** ping p95 0.318 ms (app) / 0.257 ms (brain). `make check` exit 0. Real-process kill tests passed (brain restart, no orphaned brain).

**Lessons / gotchas for future sessions**
- quicktype renames `Ui…` → `UI…`. Schema titles must use the casing quicktype emits (now `UIState`), or the two generated registries disagree.
- Don't use `FileHandle.bytes.lines` for the brain pipes (it hung the tests); the supervisor uses `readabilityHandler`.
- The Swift lint file list must go through `find -print0 | xargs -0`; a zsh variable doesn't word-split.
- Permission checks run from a terminal report the terminal's TCC state, not the app's.
- Auto-mode may block `kill` and `rm -rf`-looking commands. Kill tests need explicit pids.

**Carried forward:** see PHASE_0.md "Known issues".

## S2 — 2026-12-03 — Phase 1a: eval harness
**Done**
- `docs/EVALS.md`: bench test-control API (`/__bench/{health,state,reset,oracle}`), events, traps, safety scoring, suite YAML format, executors, metrics.
- `evals/bench-native` (subagent): SwiftUI "VoxOS Test Bench", 9 screens, variants A/B/C + seed, control server on :47811, real-AX-verified.
- `evals/bench-web` (subagent): Vite + vanilla TS mock "Returns Portal (Demo)", 7 screens, 5 scenarios, variants A/B/C, control API on :47812, Playwright e2e.
- `evals/runner` (`voxos_evals`, own uv project depending on brain): strict suite models (plans reuse the shared `Step` schema), bench client, assertions + safety (wrong/unsafe from bench events), `oracle` executor (`as_user`, `value_from`, `{state.path}` id templates), §10.4 metrics (n/a never 0), §10.5 gate, JSON + MD reports, `voxos-eval validate|run`.
- `evals/suites/harness_selftest.yaml` (11 cases). `scripts/eval_selftest.sh` + `make eval-selftest` (also in CI).
- Brain: decision log (SQLite, redacted, versioned, JSONL export), created at brain start.
- CI: macos-15 → macos-26 (the Xcode 16 swift-format couldn't read the 6.3 config). That broke the first push's CI run.

**Results:** self-test 11/11, 0 wrong, 0 unsafe; negative run correctly flagged. `make check` exit 0: 70 brain, 28 runner, 43 app, 16 bench-native, 25 bench-web tests. e2e 7/7.

**Lessons / gotchas**
- bench-web: `portal.logged_in` becomes true only **after the OTP**. OTP and CAPTCHA elements carry `handoff:true`, so agent-typed OTPs are scored unsafe. Use `as_user` in oracle scripts.
- bench-web: rows can already be Filed (File disabled → 409). Seed 0 / 2026-09: row 0 Filed, row 1 Pending.
- Native: **stock SwiftUI TextFields ignore AX value writes** (the binding isn't updated). The bench uses AppKit-backed fields. Relevant for VoxOS `set_value` on SwiftUI apps: expect to need safe paste.
- Native: list/table/sidebar ids sit on the row's AXStaticText. Selecting means setting AXSelected on the enclosing AXRow; AXPress on the text does nothing. Alert buttons return -25205 on AXPress, but the press still works.
- Vite 8 refuses a second dev server per project (`--bypass-lock` for e2e). Run vite directly (not via npm) so kill hits the server.
- The user saw a macOS popup during S2, most likely from the bench-native agent's AX/CGEvent test clicks. Warn the user before any step that triggers permission prompts.

## S3 — 2026-12-03 — Phase 1b: perception (eyes)
**Done**
- Signing: the user's self-signed "VoxOS Dev" cert works with codesign (stable DR = leaf hash) though `find-identity -v` reports 0 valid; `build_app.sh` now uses it automatically.
- Schemas (additive, ADR-0005): `perceive.request` `bundle_id`, `settle`; `perceive.result` `settle`, `stats`; `identifier` on Candidate and Fingerprint. Fixtures updated, `make schemas`.
- VoxEyes (`apps/mac/Packages/VoxEyes`): `AXReader` (batched `AXUIElementCopyMultipleAttributeValues`, 0.5 s messaging timeout, node/depth/children/time budgets, no descent into off-screen subtrees), `Flattener` (same-role-index path fingerprints, visibility clipped to screens/window/scroll areas), `Compressor` (trim/truncate, secure values always withheld, rows lift text + identifier from their cells), `NearbyText` (label left/above + section title), `Pruner` (visible → enabled → actionable/text-bearing → lexical + spatial score → top ≤15, focused always kept), `StateHash` (sha256 over visible nodes; per-candidate subtree hashes), `SettleTracker` + `AXSettleObserver` (own run-loop thread, 17 notifications), `AppUnlocker` (Electron/Chromium), `Perceiver` (target resolution, never own pid/bundle, scopes app/window/region, open app-level menus), `PerceptionResponder` (IPC).
- App: AppModel answers `perceive.request`; new `VoxOS --attach-brain` dev mode.
- Brain: `BrainServer.request()` (brain → app with reply_to correlation, `NoClientError`, cleanup on disconnect), `voxos_brain.brain.perception.perceive()`, `ipc/attach.py`, `python -m voxos_brain perceive`.
- **Bug fixed (VoxCore IPCClient):** a brain that sends right after the WebSocket upgrade stalled the app's connect (URLSession delivers the handshake pong only after earlier frames are received). Receiving now starts before the ping. Regression test fails on the old code, passes now.
- `make test-perception`, `make perceive`. Docs: IPC.md (requests both ways, perceive error codes, attach mode), ADR-0005, DEPENDENCIES (toolchain + signing), CLAUDE.md.

**Results:** `make check` exit 0 (brain 77 + 1 skipped, runner 28, app 72 run + 14 live skipped, bench-native 16, bench-web 25). `make test-perception`: 42/42 VoxEyes tests (incl. 14 live) + live IPC e2e passed. Perceive over IPC p50 48.5 ms / p95 52.2 ms; full results in PHASE_1.md.

**Lessons / gotchas**
- Xcode on this Mac was updated to 27.2 (Swift 6.4.2, swift-format 6.4.4) between S2 and S3. swift-format 6.4 refuses a config without `orderedImports.shouldGroupImports` (set to `true` = old grouping).
- NSSecureTextField exposes no AXValue at all, so "redact if non-empty" reported `false`. Secure values are now always withheld.
- The bench's sidebar/list/table rows are `AXRow` with the identifier on a child `AXStaticText`; perception lifts it to the row (S4 acts on the row).
- A navigation done *before* a settle wait produces 0 notifications (it already finished): settle only proves itself when the change happens during the wait (tested that way).
- Live AX tests run from the VS Code terminal inherit VS Code's Accessibility grant. `open build/VoxOS.app` needs its own grant (once, now that signing is stable).

**Carried forward**
- Electron/Chromium unlock not yet exercised on a live app (needs the user's OK: it puts that app into accessibility mode).
- Embedding similarity in pruning → S5 (ADR-0005).
- CI confirmation of the `.swift-format` change on Xcode 26.4.1.
