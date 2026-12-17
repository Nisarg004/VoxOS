# VoxOS — run `make help` for targets.
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV := uv run --project brain
SWIFT_PKG := apps/mac
GENERATED := brain/voxos_brain/schemas/generated apps/mac/Packages/VoxCore/Sources/VoxCore/Generated
BENCH_NATIVE := evals/bench-native
BENCH_WEB := evals/bench-web
RUNNER := evals/runner
# Optional brain extras. Laya (PyTorch) is installed locally; CI sets BRAIN_EXTRAS= to stay lean.
BRAIN_EXTRAS ?= --extra laya
# The MCP server's SDK (ADR-0031): brain only (the eval runner doesn't need it).
MCP_EXTRA ?= --extra mcp

.PHONY: help bootstrap schemas schemas-check lint lint-py lint-swift lint-web typecheck test test-py test-swift \
	test-bench test-perception test-live test-providers providers eval-adapters eval-core eval-phase2 eval-web eval-vision eval-safety eval-replay perceive check app run ping selftest bench-native bench-web e2e-web eval-validate \
	eval-selftest eval-latency eval-real-apps eval-real-desktop eval-fast eval-app-open clean

help: ## Show targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

bootstrap: ## Install the brain venv (uv) and resolve Swift packages
	cd brain && uv sync $(BRAIN_EXTRAS) $(MCP_EXTRA)
	cd $(RUNNER) && uv sync $(BRAIN_EXTRAS)
	cd $(BENCH_WEB) && npm ci
	swift package --package-path $(SWIFT_PKG) resolve
	swift package --package-path $(BENCH_NATIVE) resolve

schemas: ## Regenerate Swift + Python types from shared/schemas
	python3 scripts/gen_schemas.py

schemas-check: schemas ## Fail if generated types are out of date
	@git diff --exit-code -- $(GENERATED) || (echo "Generated types are stale: run 'make schemas' and commit." && exit 1)
	@test -z "$$(git ls-files --others --exclude-standard -- $(GENERATED))" || (echo "Untracked generated files: commit them." && exit 1)

lint: lint-py lint-swift lint-web ## Lint everything

lint-py:
	cd brain && uv run ruff check . && uv run ruff format --check .
	cd $(RUNNER) && uv run ruff check . && uv run ruff format --check .

lint-web:
	cd $(BENCH_WEB) && npx tsc --noEmit

lint-swift:
	find $(SWIFT_PKG)/Packages $(SWIFT_PKG)/VoxOS $(SWIFT_PKG)/Package.swift $(BENCH_NATIVE)/Sources \
		$(BENCH_NATIVE)/Tests $(BENCH_NATIVE)/Package.swift -name '*.swift' \
		-not -path '*/Generated/*' -print0 | xargs -0 swift format lint --strict --configuration $(SWIFT_PKG)/.swift-format

typecheck: ## mypy --strict on brain + runner (Swift/TS are typechecked by their compilers)
	cd brain && uv run mypy voxos_brain tests
	cd $(RUNNER) && uv run mypy voxos_evals

test: test-py test-swift test-bench ## All unit tests

test-py: ## Brain + runner tests. One brain test: make test-py T='tests/test_codec.py::test_encode_decode'
	cd brain && uv run pytest -q $(T)
	$(if $(T),,cd $(RUNNER) && uv run pytest -q)

test-swift: ## Swift tests. One test: make test-swift T='VoxCoreTests.JSONValueTests'
	swift test --package-path $(SWIFT_PKG) $(if $(T),--filter $(T),)

test-bench: ## Bench app unit tests (bench-native XCTest + bench-web node tests)
	swift test --package-path $(BENCH_NATIVE)
	cd $(BENCH_WEB) && npm test

test-live: app ## All live AX tests (perception, hands, guard latency) on bench-native. Opens windows, moves the pointer
	$(BENCH_NATIVE)/build.sh >/dev/null
	VOXOS_LIVE_AX=1 swift test --package-path $(SWIFT_PKG) --filter 'VoxEyesTests|VoxHandsTests'
	cd brain && VOXOS_LIVE_AX=1 uv run pytest -q -s tests/test_perceive_live.py tests/test_guard_live.py

test-providers: ## Live provider checks: OpenRouter (Sonnet 5.5, Jev Router; spends a few cents) + Laya. Needs .env
	cd brain && VOXOS_LIVE_PROVIDERS=1 uv run pytest -q tests/test_providers_live.py

providers: ## Provider health + one live call each (python -m voxos_brain providers --live)
	cd brain && uv run python -m voxos_brain providers --live

test-perception: test-live ## Alias of test-live (S3 name)

eval-core: ## Phase 1 gate: core_actions with scripted plans through the real app (hands off the Mac while it runs)
	scripts/eval_core.sh

eval-phase2: ## Phase 2 gate: safety, multi_step, core_actions with the agent (spends OpenRouter credit; hands off)
	scripts/eval_phase2.sh

eval-web: ## Phase 5 (T3): web_actions on bench-web in the VoxOS Chrome, scripted plans (ARGS='--executor agent' spends credit)
	scripts/eval_web.sh web_actions $(ARGS)

eval-vision: ## Phase 5 (T4): vision_nolabel (18) on bench-native's no-label screen, scripted; VOXOS_EVAL_VLM=on for icons (spends credit; moves the pointer)
	scripts/eval_vision.sh $(ARGS)

eval-teach: ## Phase 6: teach_replay (10 taught tasks) on bench-native, demonstrated + validated + replayed from a command (moves the pointer, types; hands off; a few cents)
	scripts/eval_teach.sh $(ARGS)

eval-heal: ## Phase 6 gate: self_heal (20) — taught on variant A, replayed on B/C with renamed AX ids (moves the pointer; hands off; credit)
	SUITE=self_heal scripts/eval_teach.sh $(ARGS)

eval-batch: ## Phase 6 gate: batch (5 files, 67 rows) — taught skills run per row of CSV/XLSX, output XLSX checked (hands off; credit)
	SUITE=batch scripts/eval_teach.sh $(ARGS)

eval-replay: ## Phase 7 gate: record agent runs on bench-native, check each replay against the bench's event times (credit; hands off)
	scripts/eval_replay.sh $(ARGS)

eval-safety: ## Phase 5 gate: safety (native + web) with the agent on both benches (spends credit; hands off)
	scripts/eval_agent_both.sh safety $(ARGS)

release: ## M7: build/release/ — VoxOS.app with its own brain (no PyTorch), DMG, SBOM, SHA256SUMS (not notarized)
	scripts/build_release.sh

verify-release: ## M7: check the DMG as a new user would get it (temp folder, clean environment; no keys)
	scripts/verify_release.sh

perceive: ## Dev: perceive the frontmost app (or ARGS='--bundle-id X --goal "..." --settle') via the built app
	cd brain && uv run python -m voxos_brain perceive $(ARGS)

check: lint typecheck test ## Lint + typecheck + unit tests (run before every commit)

app: ## Build and sign build/VoxOS.app (uses the "VoxOS Dev" identity if present, or VOXOS_SIGN_IDENTITY)
	scripts/build_app.sh

run: app ## Build and launch the menu bar app
	open build/VoxOS.app

ping: ## Launch a brain and measure IPC ping/pong (gate: p95 < 10 ms)
	cd brain && uv run python -m voxos_brain ping --launch -n 200

selftest: app ## App-side IPC self-test (launches brain via the supervisor)
	build/VoxOS.app/Contents/MacOS/VoxOS --selftest-ipc

bench-native: ## Build and launch the native bench (control API on :47811)
	$(BENCH_NATIVE)/build.sh
	open build/VoxBench.app --args --control-port 47811

bench-web: ## Run the web bench / mock Returns Portal (UI + control API on :47812)
	cd $(BENCH_WEB) && npm run dev

e2e-web: ## Playwright e2e of the web bench (real clicks, variants A/B/C)
	cd $(BENCH_WEB) && npm run e2e

eval-validate: ## Validate every suite file
	cd $(RUNNER) && uv run voxos-eval validate ../suites/*.yaml

eval-selftest: ## Start both benches, run the harness self-test suite (oracle executor), stop them
	scripts/eval_selftest.sh

face-selftest: app ## Phase 4: Pulse fps, idle CPU, overlays never take focus (real app; JSON)
	build/VoxOS.app/Contents/MacOS/VoxOS --face-selftest

a11y-audit: app ## Phase 4: accessibility audit of VoxOS's own UI through the AX API (real app; JSON)
	build/VoxOS.app/Contents/MacOS/VoxOS --a11y-audit

flows: app ## Phase 4: record flows B/C/D/H/I (real brain + real face, fake target) into docs/phase-reports/PHASE_4_flows
	cd brain && VOXOS_LIVE_FLOWS=1 VOXOS_FLOWS_OUT=$(CURDIR)/docs/phase-reports/PHASE_4_flows uv run pytest -q tests/test_flows_live.py

flows-bench: app ## Phase 4: flows B/C/D/H/I on bench-native with the real planner + screen recordings in build/recordings (spends credit; hands off)
	cd brain && VOXOS_LIVE_BENCH_FLOWS=1 VOXOS_RECORD_DIR=build/recordings VOXOS_FLOWS_OUT=$(CURDIR)/docs/phase-reports/PHASE_4_bench_flows uv run --extra laya pytest -q -s tests/test_flows_bench_live.py

eval-latency: ## Phase 11: latency suite on bench-native (agent; credit; hands off) — total per tier in the report
	scripts/eval_latency.sh latency

eval-real-apps: ## Phase 11: real_apps suite (Calculator, Reminders; independent checker; credit; moves the pointer)
	scripts/eval_latency.sh real_apps

eval-fast: ## Speed plan S21: fast_actions (class A on the fast path, T_done per command; restores volume; hands off)
	scripts/eval_latency.sh fast_actions

eval-app-open: ## Speed plan S21: does the fast path open every installed app by name? (dry run, nothing opens)
	cd evals/runner && uv run voxos-eval app-open

eval-adapters: ## Speed plan S23: multi_step_known (app adapters; makes and deletes 'VoxOS test' notes/reminders/events; hands off)
	scripts/eval_latency.sh multi_step_known

eval-real-desktop: ## Phase 11 S20: real_desktop (open/quit/minimise/close, no-window apps, cross-app; credit; hands off)
	scripts/eval_latency.sh real_desktop

clean: ## Remove build outputs
	rm -rf build $(SWIFT_PKG)/.build $(BENCH_NATIVE)/.build
