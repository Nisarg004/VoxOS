#!/usr/bin/env bash
# Phase 6 (S13): teach → replay on bench-native. A demonstrator in the eval process teaches each task with plain
# HID input (it moves the pointer and types), VoxOS validates and replays it. Hands off the Mac while it runs;
# the screen must stay unlocked. No cloud credit.
# Usage: scripts/eval_teach.sh [extra voxos-eval run args, e.g. --case teach.add_client]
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
caffeinate -d -i uv run voxos-eval run "$ROOT/evals/suites/teach_replay.yaml" --executor teach --bench native \
  --ready-timeout 60 "$@"
