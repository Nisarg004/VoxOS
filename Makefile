# VoxOS — run `make help` for targets.
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV := uv run --project brain
SWIFT_PKG := apps/mac
GENERATED := brain/voxos_brain/schemas/generated apps/mac/Packages/VoxCore/Sources/VoxCore/Generated

.PHONY: help bootstrap schemas schemas-check lint lint-py lint-swift typecheck test test-py test-swift check app run ping selftest clean

help: ## Show targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

bootstrap: ## Install the brain venv (uv) and resolve Swift packages
	cd brain && uv sync
	swift package --package-path $(SWIFT_PKG) resolve

schemas: ## Regenerate Swift + Python types from shared/schemas
	python3 scripts/gen_schemas.py

schemas-check: schemas ## Fail if generated types are out of date
	@git diff --exit-code -- $(GENERATED) || (echo "Generated types are stale: run 'make schemas' and commit." && exit 1)
	@test -z "$$(git ls-files --others --exclude-standard -- $(GENERATED))" || (echo "Untracked generated files: commit them." && exit 1)

lint: lint-py lint-swift ## Lint everything

lint-py:
	cd brain && uv run ruff check . && uv run ruff format --check .

lint-swift:
	find $(SWIFT_PKG)/Packages $(SWIFT_PKG)/VoxOS $(SWIFT_PKG)/Package.swift -name '*.swift' \
		-not -path '*/Generated/*' -print0 | xargs -0 swift format lint --strict --configuration $(SWIFT_PKG)/.swift-format

typecheck: ## mypy --strict on the brain (Swift is typechecked by the compiler)
	cd brain && uv run mypy voxos_brain tests

test: test-py test-swift ## All unit tests

test-py: ## Brain tests. One test: make test-py T='tests/test_codec.py::test_encode_decode'
	cd brain && uv run pytest -q $(T)

test-swift: ## Swift tests. One test: make test-swift T='VoxCoreTests.JSONValueTests'
	swift test --package-path $(SWIFT_PKG) $(if $(T),--filter $(T),)

check: lint typecheck test ## Lint + typecheck + unit tests (run before every commit)

app: ## Build and sign build/VoxOS.app (set VOXOS_SIGN_IDENTITY for a stable identity)
	scripts/build_app.sh

run: app ## Build and launch the menu bar app
	open build/VoxOS.app

ping: ## Launch a brain and measure IPC ping/pong (gate: p95 < 10 ms)
	cd brain && uv run python -m voxos_brain ping --launch -n 200

selftest: app ## App-side IPC self-test (launches brain via the supervisor)
	build/VoxOS.app/Contents/MacOS/VoxOS --selftest-ipc

clean: ## Remove build outputs
	rm -rf build $(SWIFT_PKG)/.build
