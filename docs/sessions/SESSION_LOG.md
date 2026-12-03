# Session log

Read this first in every session (CLAUDE.md → Session workflow). Newest entry at the bottom. The plan is in [../PLAN.md](../PLAN.md).

## Current state
- **Last completed:** S1 (Phase 0). Gate report: [../phase-reports/PHASE_0.md](../phase-reports/PHASE_0.md)
- **Next:** S2 = Phase 1a: eval harness skeleton, bench-native (SwiftUI), bench-web (Vite mock Returns Portal), suite YAML format, runner + report generator, decision-log table.
- **Blocking before S3:** a stable code-signing identity (set `VOXOS_SIGN_IDENTITY`). Otherwise Accessibility grants reset on each build.
- **Open user questions:** PLAN.md Q1–Q4.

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
