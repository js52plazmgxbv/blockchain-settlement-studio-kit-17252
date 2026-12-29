# Checkpoint M1: Container and fixtures

Dockerfile copies only app, compose mounts only app with no network, seed data is synthetic, baseline workflow runs and the behavior suite fails against it.

Exit criteria:

- dockerfile copies only app
- seed workflow runs offline
- baseline fails behavior suite

Replay with `python3 eval_logs/milestones_replay.py` from the repo root.
