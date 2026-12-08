#!/usr/bin/env bash
# Phase 5 (T4): build VoxOS.app + bench-native, start the bench, run the no-label vision suite with scripted plans
# (each step escalates T2 → T4: OCR, or the VLM for icons), stop the bench. Vision clicks move the real pointer:
# keep hands off the Mac (takeover pauses a run). Icon cases need the cloud VLM: VOXOS_EVAL_VLM=on (spends credit).
# Usage: [VOXOS_EVAL_VLM=on] scripts/eval_vision.sh [extra voxos-eval run args, e.g. --case nolabel.text.approve.A]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
if pgrep -f "build/VoxBench.app/Contents/MacOS/VoxBench" >/dev/null; then
  echo "error: a VoxOS Test Bench is already running; quit it first." >&2
  exit 2
fi
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
"$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
"$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
cd "$ROOT/evals/runner"
uv run voxos-eval run "$ROOT/evals/suites/vision_nolabel.yaml" --executor scripted --bench native --ready-timeout 60 "$@"
