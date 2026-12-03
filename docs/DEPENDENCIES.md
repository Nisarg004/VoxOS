# Dependencies (verified versions)

Rule (PRD §0.4.2, §13): versions and model names are pinned here only after checking them against the current registry or docs. **Unverified** entries are marked, and the config leaves them blank (`""`) rather than guessing.

## Toolchain (dev machine, checked 2026-12-03; re-checked in S3)
| Tool | Version | How checked |
|---|---|---|
| macOS | 27.0.1 (26A434), Apple M4 Pro, 24 GB | `sw_vers`, `sysctl` |
| Xcode | 27.2 (27B52) — updated on this Mac on 2026-12-03 between S2 and S3 (was 26.4, 17E192). CI stays on 26.4.1 (`macos-26`) | `xcodebuild -version` |
| Swift | 6.4.2 (swiftlang-6.4.2.1.9); `swift format` 6.4.4 (was 6.3 / 6.3.0). swift-format 6.4 requires `orderedImports.shouldGroupImports` in `.swift-format` (set to `true`, the old behaviour) | `swift --version`, `swift format --version` |
| uv | 0.9.24 | `uv --version` |
| Python (brain) | 3.12 (uv-managed 3.12.12) | `.python-version` |
| Node | 26.8.1 / npm 11.19.0 | used only for quicktype |
| Ollama | CLI installed, server not running | `ollama --version` |

## Python (brain) — PyPI latest checked 2026-12-03
| Package | Pinned | Use | Notes |
|---|---|---|---|
| websockets | >=17.4,<18 | IPC server/client | Uses the `websockets.asyncio` API: `serve(..., process_request=)`, `connection.respond(status, text)`, client `additional_headers`. Checked in the installed source. |
| pydantic | >=2.14,<3 | models, validation | |
| tomli-w | >=1.2,<2 | write config.toml | reading uses stdlib `tomllib` |
| opentelemetry-api / -sdk | >=1.45,<2 | spans | no exporter by default (nothing leaves the Mac) |
| datamodel-code-generator (dev) | >=0.107 | JSON Schema → Pydantic | flags in `scripts/gen_schemas.py` |
| pytest 9.2 / pytest-asyncio 1.5 / mypy 2.4 / ruff 0.17 (dev) | | | |

## Swift / Node
| Package | Pinned | Use |
|---|---|---|
| quicktype | 26.0.0 (npm, run via `npx`) | JSON Schema → Swift Codable. Its `JSONAny` class is replaced by our Sendable `JSONValue` (ADR-0002) |

## Model and provider IDs — status
| Item | Value | Status |
|---|---|---|
| Anthropic planner / VLM | `claude-sonnet-5-5` | From the current Claude model list available to this environment (Sonnet 5.5). **Re-verify against the Anthropic models API in S5** before the first call. |
| Ollama planner / VLM / embeddings | `""` | Unverified. Chosen by eval in S5 (RAM tier: 24 GB ⇒ ~8–14B planner). |
| Laya checkpoint | `""` | Unverified (package, checkpoints, API, license). S5. |
| Sarvam STT / TTS | `""` | Unverified. Check via Sarvam docs / MCP (`https://docs.sarvam.ai/_mcp/server`) in S7. |
| WhisperKit model | `""` | Unverified. S7. |
| Jev | — | Optional, off. |

## Provider access (user decision, 2026-12-03)
- **OpenRouter** (one key) for the planner/VLM and Jev. The public model list checked on 2026-12-03 (468 models) includes `anthropic/claude-sonnet-5.5` (text+image+file in, structured outputs supported) and `typesafe/jev-router` (structured outputs supported). **No Sarvam models are listed.** In S5, confirm `typesafe/jev-router` is the Jev the PRD means, and confirm structured-output behaviour through OpenRouter.
- **Sarvam direct API** (own key) for STT (saaras) + TTS (Bulbul). Verify in S7.

## Pending checks by phase
- **S5 (Phase 2):** Anthropic model IDs + structured output; Ollama `/api/chat` `format`, `num_ctx`, `keep_alive`, embeddings; Laya `predict` API and trainer.
- **S7 (Phase 3):** Sarvam realtime STT + Bulbul TTS; WhisperKit package + models; AVSpeech Hindi voices.
- **S11 (Phase 5):** Playwright CDP, ScreenCaptureKit exclusion filters, Vision OCR Hindi support.
- **S17 (Phase 9):** Next.js, R3F, drei, Motion, GSAP, Lenis (licenses).

## Code signing (dev)
| Item | Value | How checked |
|---|---|---|
| Identity | self-signed "VoxOS Dev" (SHA-1 `5F59BAF86CC976A6EBC9D8294A4451B1A497F15E`), created by the user before S3 | `security find-identity -p codesigning` (listed as `CSSMERR_TP_NOT_TRUSTED`, so not under `-v`; codesign still uses it) |
| Designated requirement | `identifier "com.voxos.app" and certificate leaf = H"5f59baf8…"` (stable across rebuilds, which is what TCC keys on) | `codesign -d -r- build/VoxOS.app` |
