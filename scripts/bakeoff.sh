#!/usr/bin/env bash
# Planner bake-off (ADR-0033): the agent suites once per model, then `voxos_brain picks` → model_picks.json.
# PAID (OpenRouter) and hands off the Mac for hours. Without BAKEOFF_PAID_OK=1 it only prints the plan.
# Usage: scripts/bakeoff.sh <baseline model id> <model id>...     SUITES="safety core_actions" to run fewer
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[[ $# -ge 2 ]] || { sed -n 2,4p "$0" >&2; exit 2; }
MODELS=("$@")
read -ra SUITES <<<"${SUITES:-safety core_actions multi_step hinglish_commands latency}"
cases=0
for s in "${SUITES[@]}"; do
  n=$(grep -c '^- id:' "$ROOT/evals/suites/$s.yaml")
  echo "$s: $n cases"
  cases=$((cases + n))
done
echo "models: ${MODELS[*]}"
echo "total: $cases cases x ${#MODELS[@]} models = $((cases * ${#MODELS[@]})) agent runs (Sonnet 5.5 measured \$0.01-0.03 per case)"
if [[ "${BAKEOFF_PAID_OK:-}" != "1" ]]; then
  echo "Nothing run. Set BAKEOFF_PAID_OK=1 to spend the credit."
  exit 0
fi
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$ROOT/evals/reports/bakeoff-$STAMP"
args=()
for m in "${MODELS[@]}"; do
  slug="${m//\//_}"
  args+=(--model "$m")
  for s in "${SUITES[@]}"; do
    # A failed case or gate makes the runner exit 1: that is a result, not a reason to stop the bake-off.
    VOXOS_EVAL_PLANNER="$m" VOXOS_EVAL_HOME="$ROOT/build/eval-home/bakeoff-$STAMP/$slug-$s" \
      "$ROOT/scripts/eval_agent_both.sh" "$s" --out "$OUT/$slug" || true
    for d in "$OUT/$slug"/*-"$s"-agent; do args+=("$d"); done
  done
done
cd "$ROOT/brain"
uv run --extra laya python -m voxos_brain picks --baseline "${MODELS[0]}" "${args[@]}" --out "$ROOT/model_picks.json"
