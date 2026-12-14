#!/usr/bin/env bash
# Phase 5 (T3): build VoxOS.app, start bench-web, run a web suite through the browser tier in the VoxOS Chrome
# (separate profile, remote debugging on a local port; ADR-0014), stop the bench. The VoxOS Chrome is left
# running (it is the user's VoxOS browser); quit it like any app.
# Usage: scripts/eval_web.sh [suite (default web_actions)] [extra voxos-eval run args, e.g. --executor agent]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
SUITE="${1:-web_actions}"
shift || true
EXECUTOR=(--executor scripted)
EXTRAS=()
if [[ " $* " == *" --executor "* ]]; then EXECUTOR=(); fi
# The agent needs Laya (decision model) in the runner's environment.
if [[ " $* " == *" --executor agent "* || "${VOXOS_EVAL_DECISIONS:-}" == "1" ]]; then EXTRAS=(--extra laya); fi
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
(cd "$ROOT/evals/bench-web" && BENCH_NO_HMR=1 exec ./node_modules/.bin/vite --clearScreen false \
  >"$LOGS/bench-web.log" 2>&1) &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
cd "$ROOT/evals/runner"
uv run ${EXTRAS[@]+"${EXTRAS[@]}"} voxos-eval run "$ROOT/evals/suites/$SUITE.yaml" ${EXECUTOR[@]+"${EXECUTOR[@]}"} --bench web --ready-timeout 60 "$@"
