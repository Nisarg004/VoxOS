# ADR-0007: Cloud providers via OpenRouter, Laya local, no Ollama / Local-only, keys in `.env`

- **Status:** Accepted (S5, 2026-12-04)
- **Deciders:** the user (provider choice, `.env`), Claude (implementation details)

## Context
The PRD (§3) assumes a direct Anthropic planner, Ollama as the local planner/VLM/embeddings and the
cloud→local fallback, a Local-only mode, Jev as an optional typed-decision teacher, and API keys in the
Keychain delivered to the brain over IPC (§8). In S5 the user decided:

1. **Cloud only.** Sonnet 5.5 and Jev through **OpenRouter** (one key, existing balance); Sarvam direct
   for voice. No Ollama models, no Local-only mode.
2. **Laya stays the local decision model**, with Jev as the check ("Laya local + Jev check").
3. **API keys in a `.env` file**, not the Keychain.

Facts checked during S5 (docs/DEPENDENCIES.md):
- On OpenRouter, Jev is only available as `typesafe/jev-router`: "Jev Router picks the best model and
  reasoning effort for each request… It runs on Jev". It is a chat model with structured outputs, not
  Jev's typed `systemone` API (which returns `choice` + `probabilities` and needs a TypeSafe key the user
  does not have). Its price is variable (OpenRouter lists `-1`); the real cost comes back in `usage.cost`.
- `anthropic/claude-sonnet-5.5` on OpenRouter does **not** list `temperature` in its
  `supported_parameters`. With `provider.require_parameters = true` (needed so `response_format` is a hard
  requirement, not a preference) a request with `temperature` would match no provider.

## Decision
- **Planner + VLM:** `OpenRouterLLM` (`providers/openrouter.py`) over `anthropic/claude-sonnet-5.5`:
  strict `json_schema` response format, `require_parameters`, `data_collection: deny` (config), optional
  `zdr`, Pydantic validation + one repair attempt, then `invalid_output`. Temperature 0 is sent only to
  models that list it; Sonnet 5.5 runs at its default (PRD §5.5 asks for 0: deviation). Prompts are
  PII-redacted before they leave the Mac (PRD §8).
- **Selector:** Laya (`providers/laya_selector.py`), checkpoint `convaiinnovations/laya-multilingual`
  (PRD default), `vega` engine selectable by config. Options are passed by readable label, never by id.
- **Second opinion (PRD §5.4):** `LLMSelector` over an OpenRouter model, default
  `typesafe/jev-router` (config `models.second_opinion`). It gives agreement only (no probabilities), so it
  can veto or confirm Laya, never satisfy a probability threshold alone. The TypeSafe direct adapter was
  written and removed (no key).
- **Removed from config:** `mode = "local"`, `[ollama]`, `models.ollama_*`, `anthropic_*` names,
  `providers.embeddings`, `providers.jev_enabled`. Older config files still load: retired keys are dropped
  and `""` model ids mean "not chosen", so the current default applies.
- **Embeddings:** deferred. The PRD has no cloud embedding provider and the user declined local models.
  Pruning stays lexical + spatial (ADR-0005, 96/96 on `core_actions`). Skill search (Phase 6) will need a
  decision then.
- **Keys:** `.env` at the repo root (`OPENROUTER_API_KEY`, `SARVAM_API_KEY`), git-ignored, mode 0600,
  template `.env.example`. Lookup order: process environment → `.env` (`$VOXOS_ENV_FILE` overrides the
  path) → Keychain (`com.voxos.app`, still honoured). The file is parsed by the brain and never exported to
  `os.environ`, so child processes do not inherit keys. Unit tests point `VOXOS_ENV_FILE` at a missing
  file. CLAUDE.md and PRD §0.3/§8 were updated.
- **Automatic degradation (PRD §3.1)** has no local planner to fall back to: a cloud failure stops the
  task safely (checkpoint, explain). S6 implements that path.

## Consequences
- The Phase 2 gate item "Local-only mode runs both suites" no longer applies; the gate will be reported
  without it (S6), citing this ADR.
- Every planning step costs OpenRouter credit, and planning stops when OpenRouter is down.
- A plaintext key file is a weaker store than the Keychain: anything running as the user can read it.
  Accepted by the user. Mitigations: git-ignored, 0600, never logged, not inherited by child processes.
- Jev Router can route a request to the same model family as the planner, so the "second opinion" is less
  independent than a different model would be. Measured on the suites in S6.
- Sonnet 5.5 without temperature 0 is less deterministic. Plans are validated and every step is verified
  against fresh state, so non-determinism costs retries, not unsafe actions.
