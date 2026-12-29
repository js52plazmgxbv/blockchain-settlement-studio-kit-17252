# Checkpoint M2: Reference hardening

Reference patch adds signature, replay, idempotency, compliance, role, money, audit, rotation, export, token, and redaction checks. Behavior suite passes in a clean temporary copy.

Exit criteria:

- reference patch applies with the pure Python diff applier
- behavior suite passes
- solve script is idempotent

Replay with `python3 eval_logs/milestones_replay.py` from the repo root.
