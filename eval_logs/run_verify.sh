#!/bin/sh
# Reproducible verification entrypoint.
# Local:  bash eval_logs/run_verify.sh
# Docker: docker compose build --no-cache, then run this script on the
# host checkout; the solve image itself contains only app/ by design.
set -eu
cd "$(dirname "$0")/.."
exec python3 eval_logs/verify.py
