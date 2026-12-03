#!/usr/bin/env bash
# Start both benches, run the harness self-test suite with the oracle executor, then stop the benches.
# Usage: scripts/eval_selftest.sh [extra voxos-eval run args, e.g. --bench web]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
pids=()
cleanup() {
  for p in "${pids[@]:-}"; do
    [ -n "$p" ] && kill "$p" 2>/dev/null || true
  done
}
trap cleanup EXIT

if [[ " $* " != *" --bench native "* ]]; then
  echo "starting bench-web on :47812 (log: $LOGS/bench-web.log)"
  # Run vite directly (not via npm) so the pid we kill on exit is the server itself.
  (cd "$ROOT/evals/bench-web" && BENCH_NO_HMR=1 exec ./node_modules/.bin/vite --clearScreen false \
    >"$LOGS/bench-web.log" 2>&1) &
  pids+=($!)
fi
if [[ " $* " != *" --bench web "* ]]; then
  echo "building + starting bench-native on :47811 (log: $LOGS/bench-native.log)"
  "$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
  "$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
  pids+=($!)
fi

cd "$ROOT/evals/runner"
uv run voxos-eval run "$ROOT/evals/suites/harness_selftest.yaml" --executor oracle --ready-timeout 60 "$@"
