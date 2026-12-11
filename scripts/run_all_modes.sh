#!/usr/bin/env bash
# Run cache-demo once per cache mode (none, 5m, 1h, miss) with the same settings,
# then print the comparison table. Every run calls the Claude API and costs money.
#
# Usage: scripts/run_all_modes.sh
#
# Settings other than CACHE_TTL (key, model, effort, chunk size, iterations) come from
# .env when it exists, or from the environment. CACHE_TTL is set by this script for each
# run; uv lets it win over any CACHE_TTL in .env.
set -euo pipefail

cd "$(dirname "$0")/.."

uv_run=(uv run)
if [[ -f .env ]]; then
  uv_run+=(--env-file .env)
fi

result=0
for ttl in none 5m 1h miss; do
  echo "=== CACHE_TTL=$ttl ==="
  status=0
  CACHE_TTL="$ttl" "${uv_run[@]}" cache-demo || status=$?
  case "$status" in
    0) ;;
    1) result=1 ;;        # this run stopped or failed; the report still shows it
    *) exit "$status" ;;  # configuration error (2) or Ctrl-C (130): stop the sweep
  esac
  echo
done

"${uv_run[@]}" cache-demo-report
exit "$result"
