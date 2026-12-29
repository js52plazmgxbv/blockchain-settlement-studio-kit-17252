# Checkpoint M4: Evidence and checksums

Mutation testing, milestone replay, SPDX inventory, model trial, integrity audit, and the SHA256SUMS manifest are generated from real runs and verify end to end.

Exit criteria:

- mutation detection rate at least 85 percent
- zero copyleft dependencies
- sha256 manifest check passes

Replay with `python3 eval_logs/milestones_replay.py` from the repo root.
