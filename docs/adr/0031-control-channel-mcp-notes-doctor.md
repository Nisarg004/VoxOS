# ADR-0031: Control channel + MCP server, per-app notes, doctor and report

- Status: Proposed (M6, 2026-12-18): built and tested with free tests; accepted after the user's review.
- Source: [MIGRATE.md](../MIGRATE.md) §4 (P0 doctor/report, P1 MCP and per-app notes), Freefall `mcp/`, `server/`,
  `app_notes.py`, `app_status.py`, `datadir.py` (MIT; ideas, not code).

## Context
Other agents (Claude Code, Codex, Cursor) can't use VoxOS. Users have no way to give an app-specific instruction
once. When something is missing (a key, a permission) there is no single command that says what and how to fix
it, and no safe way to attach logs to a bug report.

## Decisions
1. **Owner-only control channel** (`voxos_brain/control.py`), when the user turns it on: a unix socket at
   `<support>/control.sock` (0600 in the 0700 support folder; removed on stop). It doesn't reuse the app's
   WebSocket: the brain sends requests to the latest connection, so a second client would take the app's channel.
   One JSON object per line. Methods: `status`, `run_task` (text ≤ 2000 chars, optional `bundle_id`, `wait_s` ≤ 120),
   `task_status`, `tasks`, `stop`, `observe` (the app in front as ≤ 40 redacted elements: never pixels or secure
   values). Refusals: `no_app`, `busy` (a task running or waiting for the user), `bad_request`, `not_found`.
2. **Tasks from other agents run exactly like typed commands**: `VoiceService._start(..., actor="mcp")` →
   `TaskRunner` (audited with actor `mcp`, task ids `t-mcp-…`) → gates → the app's guard, in the user's mode.
   Confirmations and handoffs go to the user in the app; a caller can't approve anything. Nothing chooses a model,
   provider or mode, so Freefall's egress allowlist has nothing to guard here (revisit if that changes).
3. **MCP server** (`python -m voxos_brain mcp`, `voxos_brain/mcp_server.py`) on the **official MCP Python SDK**
   (`mcp` 2.3.0, optional extra `mcp`): stdio only, tools `voxos_status`, `voxos_observe`, `voxos_run_task`,
   `voxos_task_status`, `voxos_tasks`, `voxos_stop` with annotations (read-only / destructive). Control errors become
   tool execution errors (`ToolError` → `isError: true`). The SDK handles every protocol revision 2024-11-05 …
   2026-07-28 (the latest has no `initialize` handshake; hand-rolling both was judged too error-prone).
   No HTTP transport (would need a token and an origin check: not before there is a need).
4. **Per-app notes** (`memory/app_notes.py`, `<support>/app_notes.json` 0600): ≤ 10 apps × 5 notes × 200 chars, each
   flattened to one plain line with tags, fences, chat tokens and markers removed; keyed by bundle id or app name;
   sent as `<app_notes>` (stating they never turn a confirmation off) only while that app is the task's app.
   CLI `python -m voxos_brain notes list|add|remove|clear`. No Settings page yet.
5. **doctor / report** (`voxos_brain/doctor.py`): support folder private, config valid, each API key by name and
   where it was found (environment / .env / Keychain; never the value), `.env` permissions, the **app's** own
   permissions from `<support>/readiness.json` (written by VoxOS.app at launch, on re-checks and mode changes:
   `VoxGuard/Readiness.swift`, 0600), brain running + control channel, optional extras, audit chain. Exit 1 when
   anything is wrong. `report`: doctor + versions + the last log lines, redacted again, key values → `[key]`, any
   64-hex token → `[token]`.

## Changed after the independent review (same day)
- **Off by default**: the control socket runs only when `[agents] allow_control = true` (Settings > Privacy &
  data, "Let other agents use VoxOS (MCP)"). With 0600 alone, any program running as this user could have used
  VoxOS's Accessibility and Screen Recording grants without asking.
- **The user allows every task**: `run_task` shows a card in the app ("Another app on this Mac asks VoxOS to do
  this": the command and the app) before anything runs; no answer within 120 s = no. Audited (`mcp_request`).
- `run_task` **requires `bundle_id`**: "the app in front" would usually be the caller's own terminal or editor.
- `busy` also while teaching or while the user has a paused task (an agent's task would have discarded it).
- Callers see (`tasks`, `task_status`) and `stop` **only the tasks they started**; `observe` is audited.
- A second brain never removes a live brain's socket (liveness check on start; unlink only our own inode).
- `VoiceService` reserves the run before building the session (two commands at once can't both start).
- Notes: only the task's own app's notes (a pinned app's notes never mix with the app on screen); angle
  brackets, entities, comments and role prefixes removed.
- doctor: the Keychain is asked whether a key exists **without reading it**; tests never touch the real
  Keychain. Report scrubbing also removes key-shaped strings, uppercase tokens and the home path. Fixed: odd
  readiness.json, no pid, the support-folder check that `support_dir()` made unfalsifiable.
- **Scope cuts recorded**: MIGRATE §4's `act` and `set_mode` MCP tools are not built (an agent sending raw actions or
  changing the user's mode needs its own design); doctor doesn't call providers (`make providers` does, and costs).

## Consequences
- New files: `control.sock`, `app_notes.json`, `readiness.json` in the support folder.
- `make bootstrap` installs the `mcp` extra (`MCP_EXTRA`); the eval runner doesn't need it.
- Not done in M6: History with per-step clocks in the Console (A14), Apple on-device speech fallback (needs the
  user's OK: reverses the S7 decision), a Settings page for notes, "Copy a report" in the app, HTTP MCP.
