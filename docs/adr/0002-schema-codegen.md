# ADR-0002: Schema codegen tools and layout

**Context.** PRD §2.2 requires JSON Schemas in `shared/schemas/` with generated Swift `Codable` and Python Pydantic types (`make schemas`).

**Decision.**
- Python: `datamodel-code-generator` → `brain/voxos_brain/schemas/generated/` (Pydantic v2, `extra="forbid"`).
- Swift: `quicktype` 26.0.0 → `VoxCore/Generated/Schemas.swift`. quicktype's `JSONAny`/`JSONNull` helpers are non-`Sendable` classes that break Swift 6 strict concurrency, so `scripts/gen_schemas.py` strips them and maps free-form JSON to a hand-written `JSONValue` enum (`Sendable`, `Equatable`).
- The IPC registry (message type → payload schema) is `shared/ipc_types.json`. Both languages generate a registry from it (`ipc_registry.py`, `IPCTypes.swift`).
- Fixtures live in `shared/fixtures/`, outside `shared/schemas/`, so generators don't read them as schemas. Both test suites round-trip every fixture, which proves the two languages agree on the wire format.
- Generated code is committed; CI runs `make schemas-check` to catch stale output.
- Wire rules: absent optionals are omitted (no `null`), `ts` is epoch milliseconds (integer).

**Consequences.** `Envelope.payload` is untyped JSON on both sides and is validated per type against the registry. A schema change means editing `shared/schemas/`, running `make schemas`, and updating the fixture.
