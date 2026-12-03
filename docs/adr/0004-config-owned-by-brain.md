# ADR-0004: config.toml is owned by the brain

**Context.** PRD §3.4 puts all model IDs, thresholds and flags in `config.toml`. Swift has no TOML parser in its standard library, and most of these settings are consumed by the brain.

**Decision.** The brain loads, validates (Pydantic, unknown keys rejected) and writes `config.toml` (mode 0600). Settings the app needs (hotkeys, preview time, mode badge) will reach it over IPC, and edits from the Settings UI will go back over IPC (a `config.*` message pair, added in Phase 4). Model IDs not yet verified against provider docs default to `""`.

**Consequences.** One parser and one validator. The app works with defaults until the brain is up.
