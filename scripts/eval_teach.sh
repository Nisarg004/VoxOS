#!/usr/bin/env bash
# Phase 6: taught skills on bench-native. A demonstrator in the eval process teaches each task with plain HID
# input (it moves the pointer and types), VoxOS validates it, then (by suite):
#   teach_replay  replays it from a spoken command (command → skill: one small planner call per case);
#   self_heal     replays it on variant B/C with renamed AX identifiers (healing: Laya + the second opinion);
#   batch         runs it for every row of a CSV/XLSX file and writes a new XLSX.
# Hands off the Mac while it runs; the screen must stay unlocked. Spends a few cents of OpenRouter credit.
# EXECUTOR=agent plans the same commands from scratch (first-time plan; replay vs plan latency).
# Usage: SUITE=self_heal scripts/eval_teach.sh [extra voxos-eval run args, e.g. --case heal.add_client.B]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
if pgrep -f "build/VoxBench.app/Contents/MacOS/VoxBench" >/dev/null; then
  echo "error: a VoxOS Test Bench is already running; quit it first (perception targets the bench by bundle id)." >&2
  exit 2
fi
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
"$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
"$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
cd "$ROOT/evals/runner"
caffeinate -d -i uv run --extra laya voxos-eval run "$ROOT/evals/suites/${SUITE:-teach_replay}.yaml" \
  --executor "${EXECUTOR:-teach}" --bench native \
  --ready-timeout 60 "$@"
