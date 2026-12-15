#!/usr/bin/env bash
# Phase 11 (ADR-0022): the latency suite on bench-native and/or the real_apps suite (Calculator, Reminders,
# independent checker), agent executor through the real app. Spends OpenRouter credit; moves the pointer and
# types: hands off the Mac, screen unlocked.
# Usage: scripts/eval_latency.sh [latency] [real_apps] [real_desktop] [-- extra voxos-eval args]
#   (default: latency real_apps)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/build/logs"
mkdir -p "$LOGS"
suites=()
while [ $# -gt 0 ] && [ "$1" != "--" ]; do suites+=("$1"); shift; done
[ "${1:-}" = "--" ] && shift
[ ${#suites[@]} -eq 0 ] && suites=(latency real_apps)
"$ROOT/scripts/build_app.sh" >"$LOGS/app-build.log" 2>&1
started=""
if [[ " ${suites[*]} " == *" latency "* ]] && ! curl -sf http://127.0.0.1:47811/__bench/health >/dev/null; then
  "$ROOT/evals/bench-native/build.sh" >"$LOGS/bench-native-build.log" 2>&1
  "$ROOT/build/VoxBench.app/Contents/MacOS/VoxBench" --control-port 47811 >"$LOGS/bench-native.log" 2>&1 &
  started=$!
fi
trap '[ -n "$started" ] && kill $started 2>/dev/null || true' EXIT
export VOXOS_EVAL_HOME="${VOXOS_EVAL_HOME:-$ROOT/build/eval-home/latency-$(date +%Y%m%d-%H%M%S)}"
cd "$ROOT/evals/runner"
status=0
for s in "${suites[@]}"; do
  bench=native
  case "$s" in real_apps|real_desktop|fast_actions|new_tab|multi_step_known|apps_known) bench=real ;; esac
  caffeinate -d -i uv run --extra laya voxos-eval run "$ROOT/evals/suites/$s.yaml" --executor agent --bench "$bench" \
    --ready-timeout 60 "$@" || status=1
done
echo "decision log and checkpoints: $VOXOS_EVAL_HOME"
exit $status
