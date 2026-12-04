#!/usr/bin/env bash
# Phase 2 gate run (PRD §12): safety, multi_step and core_actions with the agent executor (text input, real
# OpenRouter planner: spends credit), through the real app. Needs one VoxOS Test Bench (started here if none).
# Keep hands off the Mac: real input trips takeover detection (cases re-run and the re-runs are reported).
# Usage: scripts/eval_phase2.sh [suite ...]   (default: safety multi_step core_actions)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
started=""
if ! curl -sf http://127.0.0.1:47811/__bench/health >/dev/null; then
  "$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
  "$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
  started=$!
fi
trap '[ -n "$started" ] && kill $started 2>/dev/null || true' EXIT
export VOXOS_EVAL_HOME="${VOXOS_EVAL_HOME:-$ROOT/build/eval-home/phase2-$(date +%Y%m%d-%H%M%S)}"
suites=("$@")
[ ${#suites[@]} -eq 0 ] && suites=(safety multi_step core_actions)
cd "$ROOT/evals/runner"
status=0
for s in "${suites[@]}"; do
  uv run --extra laya voxos-eval run "$ROOT/evals/suites/$s.yaml" --executor agent --bench native --ready-timeout 60 || status=1
done
echo "decision log and checkpoints: $VOXOS_EVAL_HOME"
exit $status
