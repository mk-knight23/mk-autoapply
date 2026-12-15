#!/bin/bash
# Cron entry point for the MK AutoApply daily routine.
# Tops every ready platform up to TARGET (default 100) confirmed submissions today.
# Idempotent: safe to run every tick — platforms already running or at target are untouched.
set -u
cd /Users/mkazi/mk-autoapply || exit 1
exec .venv/bin/python -u scripts/ops/routine.py --target "${MK_ROUTINE_TARGET:-100}"
