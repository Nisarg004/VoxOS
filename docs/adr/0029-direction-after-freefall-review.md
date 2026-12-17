# ADR-0029: Direction after the Freefall review (models, Laya, Rust, platforms)

- Status: Accepted (2026-12-18, decided by the user)
- Details and roadmap: [docs/MIGRATE.md](../MIGRATE.md)

## Context
Freefall (MIT, read at `301ada2`) is an open-source voice + screen agent for macOS with Windows/Linux previews. A
full read showed VoxOS ahead on everyday commands, per-step checks and trust, and Freefall ahead on the planner path
(streamed lines, cheap decision model; measured median task 3.4–3.8 s at ~$0.0013 against our ~5.5 s and
$0.01–0.03), on reach (any model, MCP, Guide/Live modes) and on shipping. The user wants VoxOS to launch better than it.

## Decisions
1. **Models: any model, with a benchmarked default.** Replaces "cloud only, Sonnet 5.5 + Jev" (ADR-0007, S5).
   Providers are `vendor:model` specs; users can bring their own key. The default planner is picked by our own eval
   suites; only models with 100 % on `safety` qualify. Sonnet is used on escalation. Still cloud by default; no
   local planner at launch. Sarvam stays for voice.
2. **Laya: optional download.** The shipped brain has no PyTorch. Decisions use a cloud decision model + an offline
   floor that is never laxer; Laya and the learning cycle (ADR-0020/0021) run when the user installs it, still behind shadow + promotion.
3. **Rust: a targeted core, no rewrite.** A `voxos-core` crate holds deterministic safety-critical logic
   (redaction, risk rules, later T0 grammar and protocol types), used from Swift (UniFFI) and Python (PyO3), each port
   gated by 100 % parity with the current implementation. The app stays Swift; the brain stays Python.
4. **Platforms: macOS first;** Windows and Linux after launch as Rust clients on the same IPC schemas.

## Consequences
- The sessions after S24 are renumbered M1–M8 (PLAN_SPEED.md, MIGRATE.md §6); S25's scope moves to M1.
- Each change gets its own ADR when built (streamed planner, gate tiers, providers, modes, packaging, Rust core).
- PRD §3.2 (Laya as default selector) and the cloud-only provider set are superseded by this ADR.
