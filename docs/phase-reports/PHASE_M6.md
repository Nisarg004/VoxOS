# M6: Reach (MCP server, per-app notes, doctor and report): report

**Status: built, gate pending.** Free tests only (unit tests over a real unix socket, the MCP SDK's own tool
dispatch, `make check`). Not run: a real MCP client (Claude Code) against a running VoxOS.app, and the
paid safety suite. Environment: Apple M4 Pro, macOS 27, 2026-12-18. ADR-0031.

## Gate (MIGRATE.md §6, M6) and what was checked
| Criterion | Result | Evidence |
|---|---|---|
| MCP through the gate (tests) | **met at the control-channel level (unit):** `run_task` goes through `VoiceService._start` with actor `mcp` (the same path as a typed command, so the gates and the app's guard apply); busy / no app / bad input refused; stop interrupts only a running task; results redacted for the caller; bad lines never crash the brain; the socket is 0600 and removed on stop. The SDK lists exactly the 6 tools and forwards `voxos_run_task`; a missing brain is a `ToolError` (→ `isError`). **Not tested:** a full task through the real task loop + app from an MCP client | `tests/test_control.py` (13) |
| Egress allowlist | **n/a, recorded:** no MCP tool can pick a model, provider or mode (ADR-0031 §2) | — |
| Per-app notes | **met (unit):** one plain line (tags, fences, chat tokens, markers stripped), caps, 0600, matched by bundle id or name without case, `<app_notes>` in the prompt only when the task's app has notes, before `<screen>` | `tests/test_app_notes_doctor.py` (notes: 9) |
| doctor + report (keys never shown) | **met (unit):** app permissions from readiness.json with the System Settings path, stale/missing = warning, private folder check, key names only, report scrubs key values, 64-hex tokens and PII; tail reads only the end of logs. Tried by hand in an isolated home (output looked right). The app writes readiness.json 0600 (Swift test) | `tests/test_app_notes_doctor.py` (doctor: 6), `ReadinessTests` (1) |
| History clocks (A14), "Copy a report" in the app, Apple speech fallback | **not done** (speech fallback needs the user's OK: it reverses the S7 "Sarvam only" decision) | — |
| `make check` | **exit 0**: brain 676 passed + 23 skipped, runner 62, Swift green | this commit |

## Also in this stage
- Test fix: the headless test Chromium now runs with a mock keychain (the user saw a keychain prompt per test).
- `TaskRunner.run(actor=)`, `VoiceService._start(task_id=, actor=)`, `VoiceService.current_task_id`.

## Independent gate review (2026-12-18) and fixes
Verdict: not met; "MCP through the gate" was overstated (all tests used a fake voice service). Fixed in the
follow-up commit (ADR-0031 "Changed after the independent review"): off by default; the user allows every task in
the app; `bundle_id` required; busy during teach or a paused user task; callers see and stop only their own
tasks; observe audited; live socket never removed by a second brain; start race; notes scope + sanitizer; doctor
never reads Keychain values, tests never touch the real Keychain; wider report scrubbing; doctor crashes fixed.
New evidence: **a control task runs through the real `VoiceService` → `TaskRunner` → fake app, is confirmed once
and audited with actor `mcp`** (`test_a_control_task_runs_the_real_task_loop_and_is_audited_as_mcp`); start race,
notes scope, report end to end from a log file, odd files (tests). `make check`: brain 720 + 23 skipped, runner 62,
Swift green. Still not tested: a real MCP client (Claude Code) against the running app; the confirmation card's
look in the app (it is the existing requests card with three lines).
