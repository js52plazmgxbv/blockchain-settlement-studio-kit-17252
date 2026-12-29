#!/bin/sh
# Apply the reference hardening patch with a pure Python unified diff
# applier (embedded below, identical to eval_logs/apply_patch.py), so
# this works in a bare python:3.12-slim image with no git or patch
# binaries. Works from the repo root, from solution/, and in a
# container where only app/ is present beside a copied patch file.
set -eu
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
PATCH="$SCRIPT_DIR/reference.patch"
if [ -f "$SCRIPT_DIR/../app/settlement.py" ]; then
  ROOT="$SCRIPT_DIR/.."
  if grep -q "separation of duties" "$ROOT/app/settlement.py"; then
    echo "reference patch already applied"
    exit 0
  fi
elif [ -f "/app/settlement.py" ] && [ -f "$PATCH" ]; then
  ROOT="/"
else
  echo "cannot locate app/settlement.py" >&2
  exit 1
fi
python3 - "$ROOT" "$PATCH" <<'PYEOF'
"""Pure Python unified diff applier.

Applies git-style unified diffs (the format of solution/*.patch and
eval_logs/negative/*.patch) using only the standard library, so the
verification chain runs in a bare python:3.12-slim image with no git
or patch binaries and no network.

Supported: multiple files per patch, multiple hunks per file, file
creation and deletion via /dev/null, a/ and b/ path prefixes, hunks
whose stated line numbers drifted (the context block is located by
search), and "\\ No newline at end of file" markers. Every hunk is
validated against the current file content before anything is
written, so a patch that does not apply cleanly leaves the tree
untouched and raises PatchError.
"""

import pathlib
import re

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PatchError(Exception):
    pass


def _clean_path(raw):
    path = raw.strip().split("\t")[0].strip()
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    if not path or path.startswith("/") or ".." in pathlib.PurePosixPath(path).parts:
        raise PatchError("unsafe patch path: %r" % raw)
    return path


def parse_patch(text):
    """Return a list of (old_path, new_path, hunks).

    Each hunk is (old_start, old_count, new_start, new_count, lines)
    where lines are (tag, content) with tag in " ", "-", "+".
    """
    files = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if not lines[i].startswith("--- "):
            i += 1
            continue
        old_path = _clean_path(lines[i][4:])
        if i + 1 >= len(lines) or not lines[i + 1].startswith("+++ "):
            raise PatchError("missing +++ header after %r" % lines[i])
        new_path = _clean_path(lines[i + 1][4:])
        i += 2
        hunks = []
        while i < len(lines):
            match = HUNK_RE.match(lines[i])
            if not match:
                break
            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_start = int(match.group(3))
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            i += 1
            body = []
            seen_old = seen_new = 0
            while i < len(lines) and (seen_old < old_count or seen_new < new_count):
                line = lines[i]
                if line.startswith("\\"):
                    if body:
                        tag, content = body[-1]
                        body[-1] = (tag, content, False)
                    i += 1
                    continue
                tag = line[:1] if line else " "
                if tag not in (" ", "-", "+"):
                    raise PatchError("unexpected diff line: %r" % line)
                body.append((tag, line[1:], True))
                if tag in (" ", "-"):
                    seen_old += 1
                if tag in (" ", "+"):
                    seen_new += 1
                i += 1
            if i < len(lines) and lines[i].startswith("\\"):
                if body:
                    tag, content, _ = body[-1]
                    body[-1] = (tag, content, False)
                i += 1
            if seen_old != old_count or seen_new != new_count:
                raise PatchError(
                    "hunk size mismatch: header -%d +%d, body -%d +%d"
                    % (old_count, new_count, seen_old, seen_new))
            hunks.append((old_start, old_count, new_start, new_count, body))
        if not hunks:
            raise PatchError("no hunks for %r" % (new_path or old_path))
        files.append((old_path, new_path, hunks))
    if not files:
        raise PatchError("no file diffs found in patch")
    return files


def _apply_hunks(original_lines, hunks, label):
    result = list(original_lines)
    offset = 0
    for old_start, old_count, _new_start, _new_count, body in hunks:
        expected = [content for tag, content, _nl in body if tag in (" ", "-")]
        replacement = [content for tag, content, _nl in body if tag in (" ", "+")]
        pos = (old_start - 1 if old_count else old_start) + offset
        if result[pos:pos + len(expected)] != expected:
            found = [j for j in range(len(result) - len(expected) + 1)
                     if result[j:j + len(expected)] == expected]
            if len(found) != 1:
                raise PatchError(
                    "%s: hunk at line %d does not match (%d candidate locations)"
                    % (label, old_start, len(found)))
            pos = found[0]
        result[pos:pos + len(expected)] = replacement
        offset += len(replacement) - len(expected)
    return result


def apply_unified_diff(root, patch_rel):
    """Apply the patch at root/patch_rel inside root. Returns True.

    Raises PatchError (leaving the tree untouched) when the patch
    does not apply cleanly.
    """
    root = pathlib.Path(root)
    patch_path = root / patch_rel
    files = parse_patch(patch_path.read_text(encoding="utf-8"))
    pending = []  # (target_path, new_text_or_None_for_delete)
    for old_path, new_path, hunks in files:
        label = new_path or old_path
        if old_path is None:
            original = ""
            original_lines = []
        else:
            source = root / old_path
            if not source.is_file():
                raise PatchError("%s: file to patch is missing" % old_path)
            original = source.read_text(encoding="utf-8")
            original_lines = original.splitlines()
        new_lines = _apply_hunks(original_lines, hunks, label)
        if new_path is None:
            if new_lines:
                raise PatchError("%s: deletion patch leaves content" % old_path)
            pending.append((root / old_path, None))
            continue
        ends_with_newline = True
        last_body = hunks[-1][4]
        if last_body and last_body[-1][0] in (" ", "+"):
            ends_with_newline = last_body[-1][2]
        elif original:
            ends_with_newline = original.endswith("\n")
        text = "\n".join(new_lines)
        if new_lines and ends_with_newline:
            text += "\n"
        pending.append((root / new_path, text))
        if old_path is not None and old_path != new_path:
            pending.append((root / old_path, None))
    for target, text in pending:
        if text is None:
            if target.is_file():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    return True

import sys

apply_unified_diff(sys.argv[1], sys.argv[2])
PYEOF
echo "reference patch applied"
