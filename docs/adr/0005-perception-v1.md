# ADR-0005: Perception v1 (S3) — scoring, ordering, schema additions, attach mode

**Context.** PRD §4.2 specifies the compressed screen state and the pruning pipeline. S3 builds it before any
model provider exists (providers land in S5), and the brain needs a way to exercise `perceive.request` in tests
although the app normally launches the brain.

**Decisions.**
1. **Scoring is lexical + spatial until embeddings exist.** Rule 3 names "lexical + embedding similarity". The
   embeddings provider is S5 work, so the S3 score is token overlap (recall-weighted, weak weight for verbs like
   "click" and widget nouns like "button", prefix match ≥ 4 chars, Unicode-aware so Devanagari tokenises) plus
   spatial hints: absolute ("top right") and one relative hint ("below Period", "right of Name"), whose anchor is
   the best-matching visible text and is itself never a candidate. Nearby text counts 0.6×, AXIdentifier 0.3×.
   Embedding similarity is added in S5 behind the same `Pruner` interface.
2. **Candidates are returned best first** (ids `c1…cN` in rank order — *superseded in S4 by ADR-0006 §1: ids are derived from the path; the order is still best first*). "Stable ordering" is met by deterministic
   ties (document order). The focused element is always kept, replacing the last slot if needed.
3. **Secure fields always report `value_redacted: true` and no value**, whatever the app exposes (NSSecureTextField
   exposes nothing; others expose bullets). The state hash still distinguishes "empty" from "set".
4. **Rows lift their content.** SwiftUI/AppKit put a row's text and AXIdentifier on the cell's `AXStaticText`, not
   the `AXRow`. A row (or cell) without its own text takes its label from its content (up to 4 texts) and, if it
   has no identifier, the first identifier inside it.
5. **Schema additions (all optional, additive):** `perceive.request.bundle_id` (target an app other than the
   frontmost one; never VoxOS) and `.settle` (wait for the settle rule before reading); `perceive.result.settle`
   (`outcome` quiet|timeout|skipped, `waited_ms`, `notifications`) and `.stats` (nodes, visible, eligible,
   truncated, elapsed_ms — counts only, no content); `identifier` on `Candidate` and `Fingerprint` (AXIdentifier
   is the most stable re-location key when an app sets it).
6. **Path fingerprints use same-role sibling indices** (`AXGroup[1]/AXButton[0]`), so inserting an unrelated
   sibling of another role doesn't change the path. Off-screen subtrees are kept as single nodes (not dropped) so
   sibling indices don't depend on scroll position.
7. **`VoxOS --attach-brain` (dev/test only):** the app connects to an already-running brain found in
   `$VOXOS_HOME/ipc.json`, answers its requests with no UI and no supervisor, and exits when the brain goes away.
   `python -m voxos_brain perceive` and the live e2e test use it (`voxos_brain/ipc/attach.py`). The production
   launch direction (app spawns brain, ADR-0003) is unchanged.

**Consequences.** Perception is fully testable now (unit + live on bench-native). Ranking quality on real apps
with paraphrased goals is limited until S5 adds embeddings; the S6 selector (Laya/LLM) does the final choice
anyway, so the pruner only has to keep the right element inside the top 15.
