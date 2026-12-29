#!/bin/sh
# Apply the reference hardening patch.
# Works from the repo root, from solution/, and in a container where
# only app/ is present beside a copied patch file.
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PATCH="$SCRIPT_DIR/reference.patch"
if [ -f "$SCRIPT_DIR/../app/settlement.py" ]; then
  cd "$SCRIPT_DIR/.."
  if grep -q "separation of duties" app/settlement.py; then
    echo "reference patch already applied"
    exit 0
  fi
  git apply "$PATCH" 2>/dev/null || patch -p1 < "$PATCH"
elif [ -f "/app/settlement.py" ] && [ -f "$PATCH" ]; then
  cd /
  git apply "$PATCH" 2>/dev/null || patch -p1 < "$PATCH"
else
  echo "cannot locate app/settlement.py" >&2
  exit 1
fi
echo "reference patch applied"
