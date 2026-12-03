# ADR-0003: IPC handshake details

**Context.** PRD §2.2 fixes the transport (localhost WebSocket, random port, 256-bit token, `ipc.json` mode 0600, app supervises the brain) but not who listens or how the token travels.

**Decision.** The brain is the server (binds `127.0.0.1:0`). The app generates a fresh token per launch and writes it as the first line of the brain's **stdin**, never via argv or environment variables, which other local processes can read. The brain writes `ipc.json` (0600, atomic) and prints a single `VOXOS_BRAIN_READY {...}` line on stdout. Logs go to stderr only. stdin EOF makes the brain shut down, so it cannot outlive a crashed app. Full protocol: docs/IPC.md.

**Consequences.** `ipc.json` lets tools (eval runner, `voxos_brain ping`) attach to a running brain. Binary audio frames may replace base64 `audio.frame` in Phase 3 if measurements justify it (that would need a new ADR).
