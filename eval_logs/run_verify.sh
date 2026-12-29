#!/bin/sh
# Reproducible verification entrypoint.
# Local:  bash eval_logs/run_verify.sh
# Docker: docker compose build --no-cache, then run this script on the
# host checkout; the solve image itself contains only app/ by design.
set -eu
cd "$(dirname "$0")/.."
# No bytecode writes: a normal run leaves the checkout byte identical.
export PYTHONDONTWRITEBYTECODE=1
exec python3 eval_logs/verify.py "$@"
