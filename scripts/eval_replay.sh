#!/usr/bin/env bash
# Phase 7 gate (ADR-0019): record agent runs on bench-native and check each replay against the bench's own
# event times (VOXOS_EVAL_RECORD=1). Spends OpenRouter credit (~$0.02 per case). Hands off the Mac: the
# screen is recorded (only the git-ignored build/eval-home keeps the movies) and real input pauses runs.
# Usage: scripts/eval_replay.sh [extra voxos-eval run args]   (default: 12 multi_step cases that type values)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
"$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
"$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
native=$!
trap 'kill $native 2>/dev/null || true' EXIT
export VOXOS_EVAL_HOME="${VOXOS_EVAL_HOME:-$ROOT/build/eval-home/$(date +%Y%m%d-%H%M%S)}"
export VOXOS_EVAL_RECORD=1
CASES=()
if [ "$#" -eq 0 ]; then
  for fam in form_fill_save nav_note count_then_form hindi_name_email; do
    for v in A B C; do CASES+=(--case "native.$fam.$v"); done
  done
fi
cd "$ROOT/evals/runner"
caffeinate -d -i uv run --extra laya voxos-eval run "$ROOT/evals/suites/multi_step.yaml" --executor agent \
  --ready-timeout 60 ${CASES[@]+"${CASES[@]}"} "$@"
