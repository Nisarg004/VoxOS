#!/usr/bin/env bash
# Phase 1 gate run: build VoxOS.app + bench-native, start one bench, run core_actions with scripted plans
# through the real app (T0/T2), stop the bench. Takeover detection is live: keep hands off the Mac while it runs
# (cases wait for 1.5 s of input idleness and re-run after a takeover; both are reported).
# Usage: scripts/eval_core.sh [extra voxos-eval run args, e.g. --case native.form.save.A]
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
uv run voxos-eval run "$ROOT/evals/suites/core_actions.yaml" --executor scripted --bench native --ready-timeout 60 "$@"
