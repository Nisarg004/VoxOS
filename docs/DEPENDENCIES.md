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
| Ollama | CLI 0.32.14 / app server 0.20.5 installed; **not used** (ADR-0007) | `ollama --version`, `/api/version` |

## MCP (checked 2026-12-18, M6, ADR-0031)
| Item | Version | How checked |
|---|---|---|
| MCP spec | latest revision **2026-07-28** (no `initialize` handshake: version in `_meta`, `server/discover`); handshake revisions up to 2025-11-25. stdio: newline-delimited JSON-RPC, nothing but MCP messages on stdout, logs on stderr. Tool failures are results with `isError: true`, unknown tools are protocol errors | modelcontextprotocol.io/specification (latest, 2026-07-28 stdio + tools pages, 2025-11-25 lifecycle + ping), read 2026-12-18 |
| `mcp` (Python SDK) | **2.3.0** (`mcp>=2.3,<3`, extra `mcp`). `MCPServer` (FastMCP was renamed in 2.x), `run("stdio")`; supports 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25, 2026-07-28 (`mcp.types.version.SUPPORTED_PROTOCOL_VERSIONS`); `ToolError` → `isError` result | installed source, `uv run --with mcp==2.3.0` |

## Python (brain) — PyPI latest checked 2026-12-03
| Package | Pinned | Use | Notes |
|---|---|---|---|
| websockets | >=17.4,<18 | IPC server/client | Uses the `websockets.asyncio` API: `serve(..., process_request=)`, `connection.respond(status, text)`, client `additional_headers`. Checked in the installed source. |
| pydantic | >=2.14,<3 | models, validation | |
| tomli-w | >=1.2,<2 | write config.toml | reading uses stdlib `tomllib` |
| opentelemetry-api / -sdk | >=1.45,<2 | spans | no exporter by default (nothing leaves the Mac) |
| datamodel-code-generator (dev) | >=0.107 | JSON Schema → Pydantic | flags in `scripts/gen_schemas.py` |
| pytest 9.2 / pytest-asyncio 1.5 / mypy 2.4 / ruff 0.17 (dev) | | | |
| httpx | >=0.29,<0.30 (0.29.0) | OpenRouter client | PyPI checked 2026-12-04 |
| laya (extra `laya`) | >=0.5.12,<0.6 (0.5.12) | local decision model | Apache-2.0. Pulls torch 2.15.0, transformers 5.25.1, vegaml 0.20.8, huggingface-hub 2.5.0. Installed by `make bootstrap`; CI runs `BRAIN_EXTRAS=` without it |

## Swift / Node
| Package | Pinned | Use |
|---|---|---|
| quicktype | 26.0.0 (npm, run via `npx`) | JSON Schema → Swift Codable. Its `JSONAny` class is replaced by our Sendable `JSONValue` (ADR-0002) |

## Model and provider IDs — status (S5, 2026-12-04; ADR-0007)
| Item | Value | Status |
|---|---|---|
| Planner / VLM | `anthropic/claude-sonnet-5.5` (OpenRouter) | **Verified** in the live model list (468 models, 2026-12-04): context 1,000,000; $2 / $10 per M tokens in/out; `supported_parameters` include `response_format`, `structured_outputs`, `max_tokens`, `reasoning`, **not `temperature`**. Live call OK (S5 results below). |
| Second opinion | `typesafe/jev-router` (OpenRouter) | **Verified** listed; description: "Jev Router picks the best model and reasoning effort for each request… runs on Jev, TypeSafe's first System One model". Pricing `-1` (variable; billed at the routed model's price). Supports `structured_outputs`, `temperature`, `logprobs`. It is not Jev's typed `systemone` API. |
| Jev typed API | `https://api.typesafe.ai/v1/systemone`, model `jev-latest` | Documented at docs.typesafe.ai (state + questions → `choice`, `probabilities`, `confidence`; ≤255 options). **Not used**: needs a TypeSafe key the user does not have. |
| Laya checkpoint | `convaiinnovations/laya-multilingual` | **Verified**: mmBERT-base 307M + head (322M), Apache-2.0, 100+ languages incl. Hindi, 1,024-token default context (256 for options), ships uncalibrated (over-confident). ~650 MB download from the Hugging Face Hub, cached on first load. `vega` (Qwen3.5-0.8B reader + 14.3M engine, Apache-2.0) is selectable. |
| Ollama models / embeddings | — | **Not used** (user decision, ADR-0007). Embeddings deferred. |
| Sarvam STT | `saaras:v4` | **Verified** (docs.sarvam.ai 2026-12-04 + live calls S7). Realtime WS `/speech-to-text-realtime/ws`, REST `/speech-to-text` (≤ 30 s). |
| Sarvam TTS | `bulbul:v3` (speakers `shubh`, `priya`, `rahul`, … lower-case) | **Verified** live S7. `bulbul:v4-flash` (cheaper, persona speaker names) not adopted yet. |
| WhisperKit model | `""` | S7 (only if the user wants a local STT fallback). |

### OpenRouter API facts used (docs checked 2026-12-04)
- Base `https://openrouter.ai/api/v1`; `POST /chat/completions`; `Authorization: Bearer <key>` (keys `sk-or-v1-…`).
- `response_format: {"type": "json_schema", "json_schema": {"name", "strict": true, "schema"}}`. Without `provider.require_parameters: true`, response_format is only a preference and may be ignored.
- `provider.data_collection` (`allow`/`deny`), `provider.zdr` (bool), `allow_fallbacks`.
- Reply: `choices[0].message.content`, `finish_reason`; `usage.prompt_tokens`, `completion_tokens`, `cost` (USD).
- Errors `{"error": {"code", "message", "metadata"}}`: 401 auth, 402 credits, 403 guardrail/budget (`metadata.limit_source`), 408, 429 (honour `Retry-After`), 502/503/524/529 provider/edge failures.
- `GET /key` → `data.limit_remaining`, `usage`, … (used for health; spends nothing). `GET /models` (public) → `supported_parameters`.

### OpenRouter model list (checked live 2026-12-18, M2)
- `GET /models` needs no key: 473 entries. `anthropic/claude-sonnet-5.5` still listed at $2 / $10 per M tokens;
  `anthropic/claude-haiku-5.5` $0.10 / $0.50, `openai/gpt-6-luna` $0.10 / $0.50, `google/gemini-3.1-flash-lite`
  $0.25 / $1.50: all list structured outputs and images. Candidates for the bake-off, none measured yet.
- `:batch` entries are "served by the Batch API" (docs: guides/routing/model-variants), which is asynchronous (docs:
  batch-quickstart). `~vendor/x-latest` "always redirects to the latest model" (their own description).

### Laya facts used (PyPI README 0.5.12, HF model cards, measured on this Mac)
- `laya.load("<repo>")` (classic) or `laya.load()` (vega). `agent.predict(state, {qid: {"type": "choice"|"score"|"noul", "instructions", "criteria"}})` → `answers[qid]` with `choice`, `probabilities` (keyed by option label), `answer_confidence`; score → `probabilities` keyed `"0".."n"` (its `score` is an expected value); noul → `noul`. vega adds `prediction_set`, `abstain`, `unbound`, `route`.
- Keep ≤ ~20 options (shared 256-token option budget). Device auto: CUDA → MPS → CPU. `USE_TF=0`.
- **Measured (M4 Pro, MPS):** multilingual load 3.6–4.1 s when cached (35 s with first download); warm decision 12–23 ms (first call ~1.4 s / 0.33 s: kernel compile); vega load 74.5 s first time, ~48 ms per decision.
- **Option labels matter:** with ids as option names ("c1"…"c4") multilingual chose the text field "Name" for "Save the document" at p 0.64; with readable labels both engines got 5/6 on a 6-case probe. Multilingual's miss: Hindi "export" → "Edit" at p 0.39. vega's miss abstained (`route=review`, set of 3). Too small to choose an engine: S6 decides by eval.

### S5 live results (`python -m voxos_brain providers --live`, 2026-12-04)
| Provider | Result | Latency | Cost |
|---|---|---|---|
| OpenRouter health (`GET /key`) | ok | 372–397 ms | 0 |
| Sonnet 5.5 planner, strict JSON | valid on attempt 1 (364 in / 78 out tokens) | 3,378 ms | $0.001508 |
| Jev Router second opinion | chose the right option | 1,823 ms | $0.0000377 |
| Laya multilingual | right option, p 0.97, margin 0.95 | 332 ms (cold MPS) | local |
`make test-providers`: 5/5 passed (Sonnet 5.5 + Jev Router structured output, second-opinion decision, bad key → `auth`, Laya).

### S6 facts and measurements (2026-12-04)
- **Prompt caching** (OpenRouter docs, prompt-caching page, read 2026-12-04): Claude via `cache_control:
  {"type": "ephemeral"}` on a content block (≤ 4 breakpoints) or at the request root (automatic breakpoint);
  minimum 512 tokens for Sonnet 5.5; TTL 5 min (or `"ttl": "1h"`); writes 1.25× (1 h: 2×), reads 0.1×;
  usage in `usage.prompt_tokens_details.cached_tokens` / `cache_write_tokens`. **Measured** with strict
  `json_schema` + `require_parameters`: the block marker alone gave no hit; adding the root marker did — repeat
  call 3,798 of 3,802 prompt tokens cached, $0.010483 → $0.001368. `OpenRouterLLM` sends both for `anthropic/*`.
- Planner prompt size: system prompt + strict `PlanReply` schema ≈ 3.8k input tokens before the command/screen;
  with a 60-candidate bench screen ≈ 5.5k; replies 100–900 output tokens.
- **Laya as router** (12 labelled commands, `brain/voxos_brain/brain/router.py` intents): multilingual 5/12, vega
  4/12 (short labels 6/12), often confidently wrong. **Laya risk score:** 57/57 pilot steps "medium". Both are
  shadow-only until calibration (ADR-0008). Vega's first load fell back to reference PyTorch kernels
  (`causal_conv1d`, `flash-linear-attention` not installed) and took minutes.
- **Laya engine for targets** (247 verified target decisions from the Phase 2 gate run, replayed offline):
  multilingual 156/247 (63.2%), p50 26 ms; vega 140/247 (56.7%), p50 109 ms → multilingual stays the default.

### Sarvam facts used (docs.sarvam.ai, read 2026-12-04; ADR-0009)
- Auth header `api-subscription-key` (REST) / `API-Subscription-Key` (WebSocket); key never in a query string.
- Realtime STT `wss://api.sarvam.ai/speech-to-text-realtime/ws?language_code=&model=saaras:v4&stream_type=fast|balanced&mode=transcribe|codemix|translit&endpointing=vad|manual&encoding=linear16&sample_rate=16000`. Client: `{"event":"audio_input","audio":b64}` (~100 ms chunks; `chunk_too_large` at 16,000 bytes), `speech_start`/`speech_end`/`flush` (manual), `end`. Server: `session.begin`, `transcript.partial`, `transcript.final` (`language`, `language_confidence`), `vad.*`, `error` (`is_fatal`), `session.end`. 60 s inactivity → close 1008; close 1003 = rate/quota/key. Realtime uses `language_code=auto`, REST uses `unknown`.
- REST STT multipart `file`, `model`, `mode`, `language_code`; response `transcript`, `language_code`, `language_probability`.
- TTS `POST /text-to-speech` JSON `text` (≤ 2,500), `language_code`, `model`, `speaker`, `pace`, `speech_sample_rate`, `output_audio_codec` → `audios[]` base64.
- Pricing (₹, excl. GST, PAYG): STT ₹0.49/min; TTS bulbul:v3 ₹3 / 1,000 chars (v4-flash ₹2). ₹100 free credit on signup. Documented 150 req/min; **this key was rate-limited earlier** during batch runs (S7): pace 0.8 s + backoff.
- SDK `sarvamai` 0.1.50 (PyPI, 2026-11-27) not used: its README shows retired names.
- **Measured (S7):** TTS ≈ 0.9 s for a short sentence; REST STT p50 ≈ 230 ms; realtime final 130–490 ms after key-up for control words, 161 ms for a 1.45 s command through the real app; pinned hi-IN partials can precede the end of speech; auto mode garbles short-word partials and sometimes detects Gujarati.

## Fonts (S9, PRD §11.1; ADR-0012)
Downloaded 2026-12-05 from `https://raw.githubusercontent.com/google/fonts/main/ofl/<family>/` (variable TTFs), all
SIL Open Font License 1.1 (licence text shipped next to each font as `OFL-<Family>.txt`). Location:
`apps/mac/Packages/VoxFace/Sources/VoxFace/Resources/Fonts`, copied to `VoxOS.app/Contents/Resources/Fonts`.

| File | Size | SHA-256 (prefix) |
|---|---|---|
| Inter.ttf | 876576 B | `29160a80ff49ddca…` |
| JetBrainsMono.ttf | 187208 B | `48715a42ec242c21…` |
| NotoSansDevanagari.ttf | 641944 B | `14ec4af41f274822…` |
| SpaceGrotesk.ttf | 136676 B | `acad6de1fc93436f…` |

Families registered (measured, `VoxOS --face-selftest`): Inter, JetBrains Mono, Noto Sans Devanagari, Space Grotesk.

## Browser tier (T3, S11, checked 2026-12-08)
| Item | Version / fact | How checked |
|---|---|---|
| Playwright (Python) | `playwright` 1.65.3 (PyPI, uploaded 2026-12-01; macOS arm64 wheel). Only the bundled driver is used: `connect_over_cdp` needs no downloaded browser | PyPI JSON API; `uv add` |
| Google Chrome (this Mac) | 158.0.8127.108 | `Google Chrome --version` |
| Remote debugging | Since Chrome 136 `--remote-debugging-port`/`--remote-debugging-pipe` are ignored on the **default** user-data dir; they work with a non-default `--user-data-dir` (which also uses a different encryption key). The VoxOS profile is such a directory. | [Chrome blog: "Changes to remote debugging switches to improve security"](https://developer.chrome.com/blog/remote-debugging-port); verified by launching Chrome 158 with the VoxOS profile and connecting (S11 spike: connect 26 ms) |
| `--remote-debugging-port=0` | Chrome picks a free port and writes it (and the browser target path) to `<user-data-dir>/DevToolsActivePort` | observed (S11) |
| Windowless Chrome | With every tab closed Chrome keeps running; `connect_over_cdp` then fails (`Browser.setDownloadBehavior: Browser context management is not supported`) or sees no context. `PUT /json/new?about:blank` opens a tab first | reproduced (S11), regression test |
| Background rendering | `--disable-backgrounding-occluded-windows`, `--disable-renderer-backgrounding`, `--disable-background-timer-throttling` keep a VoxOS Chrome behind other windows rendering (Playwright's actionability checks wait for animation frames) | Chromium switches (also used by Playwright's own launcher); S11 runs with the window in the background and the screen locked |
| Test browser | Playwright's Chrome for Testing build (`~/Library/Caches/ms-playwright/chromium-1255`, from bench-web's `@playwright/test` 1.65.2) runs the brain's headless T3 tests; skipped when absent (CI) | `tests/test_browser.py` |

## Vision tier (T4, S12, checked 2026-12-08 on this Mac)
| Item | Fact | How checked |
|---|---|---|
| ScreenCaptureKit | `SCShareableContent` + `SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow:))` captures one window (2400×1642 px for a 1200×821 pt window) in 76–95 ms; a bare CLI must initialize AppKit (`NSApplication.shared`) first or CoreGraphics asserts | S12 spike + the app's `vision.capture` (capture p50 178 ms incl. OCR request setup in the suite run) |
| Screen Recording (TCC) | `CGPreflightScreenCaptureAccess()` = true for processes started from this IDE's terminal (the responsible app holds the grant) | S12 spike, live runs |
| Apple Vision OCR | `VNRecognizeTextRequest.supportedRecognitionLanguages` includes **hi-IN** and **mr-IN** (and en-US). `.accurate` en-US on a 2400×1642 capture: 140–230 ms warm; the first pass in a new process 23–25 s (model load); `hi-IN` + `en-US`: 11.5 s on its first use; `.fast` 74 ms | S12 spike; `VisionCaptureTests` |
| Window hit test | `CGWindowListCopyWindowInfo` lists the Dock's transparent full-screen window (layer 20) above all apps: it can't say who gets a click. `AXUIElementCopyElementAtPosition` + `AXUIElementGetPid` does (it returns the app even for a Canvas with no AX children) | S12 live run (0/18 → 18/18 after the change) |
| VLM | OpenRouter `anthropic/claude-sonnet-5.5` with a JPEG `image_url` part and strict JSON output: grounding p50 2.6 s, p95 4.9 s; 12 icon groundings cost $0.052 in total | `vision_nolabel` run 20261208-184136 |
| pyobjc-framework-Quartz 13.1 (eval runner only) | PyPI latest 13.1, Python ≥ 3.11; `CGEventCreateMouseEvent` / `CGEventPost` / `CGEventPostToPid` / `CGEventKeyboardSetUnicodeString` used by the teach demonstrator | PyPI JSON API 2026-12-08; `uv add` + import |
| Synthetic input from another process (S13) | Mouse events posted at `kCGHIDEventTap` from the eval process reach the bench **and** NSEvent global monitors. Keyboard events posted there never reached the bench's text field (three variants tried: unicode string on keycode 0, real key codes, an HID-state event source); posted with `CGEventPostToPid` they do, but global monitors don't see them. So the teach recorder detects typing from the app's AX value changes (`kAXValueChangedNotification` on the focused text input), not from key events | live tests on this Mac, S13 (scratch scripts, bench state read back) |
| AX hit test at input time | `AXUIElementCopyElementAtPosition` + parent chain (role, identifier, title, frame) names the clicked element reliably; a geometric hit test on the last settled read picked a stale context-menu item still in the tree (S13 `teach.note` 0/1 → 10/10 after the change) | S13 live runs |
| openpyxl 3.1.5 (brain) | PyPI latest 3.1.5 (uploaded 2024-06-28, Python ≥ 3.8); batch reads `.xlsx` with `load_workbook(read_only=True, data_only=True)` (first sheet, cached formula values) and writes the new result file; `types-openpyxl` 3.1.5.20261204 (dev, mypy) | PyPI JSON API 2026-12-12; `uv add`; `test_skill_batch.py` |
| OpenRouter key expiry | An expired key answers `auth: API key expired` on completion calls; the brain reports it as `ProviderError(kind=auth)`, and command → skill then falls back to planning (which needs the same key). The user renewed the key during S14 | S14 live run 2026-12-12 |

## Run recorder (S16, checked 2026-12-15 on this Mac; ADR-0019)
| Item | Fact | How checked |
|---|---|---|
| ScreenCaptureKit stream | `SCStream` with `SCContentFilter(display:excludingWindows:)`, `minimumFrameInterval` 1/10 s, BGRA at 1920×1246 for the 1512×982 pt built-in display: 9.9–10.0 frames/s delivered while the screen changes; start (shareable content + first frame) 0.68 s | smoke test + 12 eval runs |
| Frame times | Each sample's presentation time is on the host clock (`CMClockGetHostTimeClock`): mapping it to the wall clock (wall now − (host now − pts)) put typed values on screen 16–105 ms after the bench's own event times, never before | `make eval-replay` (15 values) |
| Frame status | Only frames whose `SCStreamFrameInfo.status` is `.complete` carry new content; idle frames are skipped and the previous frame is held | `RecordingWriter`; runs |
| AVAssetWriter | H.264 `.mov`, `startSession(atSourceTime:)` = first frame, `endSession(atSourceTime:)` holds the last frame to the stop time: movie duration = ended − started within 1 ms; ≈ 4 MB/min | `RecordingTests`; eval runs |
| AVAssetImageGenerator | Zero tolerance returns the frame at or before the time; a time past the end fails (`AVFoundationErrorDomain -11832 "Cannot Open"`), so readers clamp to the duration | S16 live (the Hindi re-run) |
| Secure input | `IsSecureEventInputEnabled()` (Carbon) is checked per frame; true while any app has a password field focused or global secure keyboard entry on | ADR-0019; unit-tested through the writer (blank spans) |

## Laya learning API (S17, laya 0.5.12 installed, read from the package's own docstrings 2026-12-15; ADR-0020)
| Item | Fact | How checked |
|---|---|---|
| Calibration records | `(qtype, logits, target, k)`: qtype int (`QTYPES` choice 0, score 1, noul 2), target a **distribution vector** (an index is refused) | `inspect` + calls on synthetic data |
| `fit_temperature_map(records, compute_ece=False, seed=0)` | NLL/LBFGS; type-level scalar needs ≥ `MIN_TYPE_N` = 10, per-bucket (`temp_bucket`: choice:2, 3-5, 6-10, 11+) ≥ `MIN_BUCKET_N` = **2000**; clamped to [0.5, 5.0]; its own `compute_ece` holdout leaves buckets under the floor out of the eval (so ECE comes back NaN on small data) | same |
| `fit_binning_map(records, temperature, temperature_by_options, bins=15, min_bucket_n=200)` + `apply_binning_map(conf, bucket, map)` | per-bucket histogram binning of the top-1 confidence; buckets not fitted pass through unchanged | same |
| `ece_score(conf, correct, bins=15)`; `laya.train.evaluate_records` | ECE, accuracy, Brier (`brier_top1`) | same |
| `laya.train.finetune(data, model_dir, output_dir, config=TrainConfig(...), device="auto")` | data = JSONL `{state, questions, gold}` / `{state, questions, expected}` or CSV; output loads with `laya.load(output_dir)`; calibrates on a held-out slice taken before training (`calib_frac` 0.1, `calib_max` 400); `TrainConfig` defaults epochs 4, micro_batch 8, grad_accum 8, `loss="rlcd"` | docstrings (used in S18) |
| Checkpoint | `convaiinnovations/laya-multilingual` snapshot is 647 MB in the HF cache (`model.safetensors`, `encoder/`, `tokenizer/`, `rl_agent_config.json`); `train.resolve_checkpoint_dir` finds it | `du` |
| Agent | `fit_temperatures`, `fit_binning`, `save_calibration`, `load_calibration` exist on `laya.Agent` (to install a calibration in S18) | `dir()` |

## Pending checks by phase
- **S5/S6 (Phase 2):** done (above). Laya trainer / calibration API → Phase 8.
- **S7 (Phase 3):** Sarvam realtime STT + Bulbul TTS done (above). WhisperKit dropped (user, ADR-0009). AVSpeech Hindi voice availability on the user's Mac: check in S8.
- **S11 (Phase 5a):** Playwright CDP done (above).
- **S12 (Phase 5b):** ScreenCaptureKit, Vision OCR (Hindi supported), VLM grounding done (above).
- **S13 (Phase 6a):** teach recorder input sources and the eval demonstrator (above).
- **S14 (Phase 6b):** openpyxl for batch (above; pandas not needed).
- **S17 (Phase 8a):** Laya calibration/training API (above).
- **S19 (Phase 9):** Next.js, R3F, drei, Motion, GSAP, Lenis (licenses).

## Code signing (dev)
| Item | Value | How checked |
|---|---|---|
| Identity | self-signed "VoxOS Dev" (SHA-1 `5F59BAF86CC976A6EBC9D8294A4451B1A497F15E`), created by the user before S3 | `security find-identity -p codesigning` (listed as `CSSMERR_TP_NOT_TRUSTED`, so not under `-v`; codesign still uses it) |
| Designated requirement | `identifier "com.voxos.app" and certificate leaf = H"5f59baf8…"` (stable across rebuilds, which is what TCC keys on) | `codesign -d -r- build/VoxOS.app` |
