#!/usr/bin/env bash
# Local runs: smoke-check the entry points, then the full test-split eval per version, then stats.
# VERSIONS sets the order (default: v2 v1_5 v1, so the prompt-vs-code comparison is ready first).
# SKIP_SMOKE=1 skips the smoke checks. MULTITURN=1 also runs v2 on the multi-turn set.
set -uo pipefail
cd "$(dirname "$0")/.."
export PYTHONUNBUFFERED=1
log() { printf '\n=== %s  %s\n' "$(date +%H:%M:%S)" "$*"; }
latest() { ls -t results/"$1"_default_"$2"_*.jsonl 2>/dev/null | head -1; }
stats() {
  local a b
  a=$(latest "$1" test) b=$(latest "$2" test)
  if [[ -n "$a" && -n "$b" ]]; then log "stats: $1 vs $2"; uv run python -m evals.stats "$a" "$b" --out "results/compare_$1_vs_$2.md" --force | grep "^|\|^##\|Repeat"; fi
}

if [[ "${SKIP_SMOKE:-0}" != 1 ]]; then
  log "smoke: try_agent v2 towels at 23:10"
  uv run python -m scripts.try_agent --version v2 --time "2026-12-04 23:10" --message "Can I get extra towels?" 2>&1 | grep "^Reply:\|^Action"
  log "smoke: judge calibration"
  uv run python -m evals.judge_calibration 2>&1 | grep -E "BAD|verdicts"
fi

for version in ${VERSIONS:-v2 v1_5 v1}; do
  log "full test run: $version, 3 repeats"
  uv run python -m evals.run_eval --version "$version" --dataset test --repeats 3 2>&1 | grep -A14 "runs completed"
  [[ "$version" == v1_5 ]] && stats v1_5 v2
  [[ "$version" == v1 ]] && stats v1 v2
done

if [[ "${MULTITURN:-0}" == 1 ]]; then
  log "multi-turn: v2"
  uv run python -m evals.run_eval --version v2 --dataset multiturn --repeats 1 2>&1 | grep -A14 "runs completed"
fi
log "done"
