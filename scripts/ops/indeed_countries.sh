#!/usr/bin/env bash
# Run Indeed by country, sequentially: one account, one tab set, so rate limits and
# duplicate detection stay honest. Each region uses its own queue.
set -u
cd "$(cd "$(dirname "$0")/../.." && pwd)" || exit 1

TARGET="${TARGET:-12}"
for CC in US CA IN SG AE GB; do
  # macOS ships bash 3.2: no ${VAR,,} lowercase expansion.
  LC=$(printf '%s' "$CC" | tr '[:upper:]' '[:lower:]')
  Q="queue/portal_indeed_${LC}.jsonl"
  if [ ! -s "$Q" ]; then
    echo "[skip] $CC — no queue ($Q)"
    continue
  fi
  echo "=== $CC (target $TARGET) $(date +%H:%M:%S) ==="
  .venv/bin/python -u scripts/run.py --platform indeed --send \
      --target-sent "$TARGET" --region "$CC" >> "logs/runs/indeed-${LC}-$(date +%H%M).log" 2>&1
  echo "[$CC] exit=$? $(date +%H:%M:%S)"
  sleep 25
done
echo "ALL REGIONS DONE $(date +%H:%M:%S)"
