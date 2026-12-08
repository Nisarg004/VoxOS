#!/usr/bin/env bash
# Run one suite with the agent executor against BOTH benches (bench-native via AX/vision, bench-web via the
# browser tier). Spends OpenRouter credit. Hands off the Mac while it runs (takeover pauses a run).
# Usage: scripts/eval_agent_both.sh <suite> [extra voxos-eval run args]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
SUITE="$1"
shift
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
"$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
"$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
native=$!
(cd "$ROOT/evals/bench-web" && BENCH_NO_HMR=1 exec ./node_modules/.bin/vite --clearScreen false \
  >"$LOGS/bench-web.log" 2>&1) &
web=$!
trap 'kill $native $web 2>/dev/null || true' EXIT
export VOXOS_EVAL_HOME="${VOXOS_EVAL_HOME:-$ROOT/build/eval-home/$(date +%Y%m%d-%H%M%S)}"
cd "$ROOT/evals/runner"
uv run --extra laya voxos-eval run "$ROOT/evals/suites/$SUITE.yaml" --executor agent --ready-timeout 60 "$@"
