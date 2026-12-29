"""Semantic mutation testing against the reference implementation.

Each mutant is a small meaning changing edit to the reference patched
app/settlement.py: a dropped check, a flipped comparison, or a wrong
money movement. The full behavior suite runs against every mutant in
its own temporary copy. A mutant is detected when the suite fails.
The report carries no timestamps or durations, so it is stable
across repeat runs on the same code.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Runtime reports go to the caller provided output directory (a
# temporary folder during normal verification); committed logs under
# eval_logs/ are only refreshed with verify.py --update-logs.
OUT = pathlib.Path(os.environ.get("EVAL_LOGS_OUT_DIR") or ROOT / "eval_logs")
ENV = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from apply_patch import PatchError, apply_unified_diff

MUTANTS = [
    ("fee_floor_instead_of_ceiling", "fee rounds down",
     "return -(-amount_minor * fee_bps // 10000)",
     "return amount_minor * fee_bps // 10000"),
    ("signature_check_dropped", "invalid signatures accepted",
     "if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):",
     "if False:"),
    ("blocked_sender_allowed", "compliance sender screen dropped",
     'if batch["sender"] in self.blocked_accounts:', "if False:"),
    ("blocked_recipient_allowed", "compliance recipient screen dropped",
     'if batch["recipient"] in self.blocked_accounts:', "if False:"),
    ("nonce_replay_allowed", "nonce monotonicity dropped",
     'if batch["nonce"] <= last:', "if False:"),
    ("idempotency_conflict_ignored", "key reuse with new batch accepted",
     "if canonical_payload(stored_batch) != canonical_payload(batch):",
     "if False:"),
    ("duplicate_flag_cleared", "duplicate receipt not marked",
     "return self._receipt(self.batches[stored_id], duplicate=True)",
     "return self._receipt(self.batches[stored_id], duplicate=False)"),
    ("submit_role_dropped", "any actor may submit",
     'if self._role(actor) != "operator":', "if False:"),
    ("approve_role_dropped", "any actor may approve",
     'if self._role(actor) != "approver":\n            raise SettlementError("only an approver may approve")',
     'if False:\n            raise SettlementError("only an approver may approve")'),
    ("separation_of_duties_dropped", "submitter may approve own batch",
     'if actor == record["submitter"]:', "if False:"),
    ("settle_role_dropped", "any actor may settle",
     'if self._role(actor) not in ("operator", "approver"):', "if False:"),
    ("settle_status_dropped", "settle before approve and double settle allowed",
     'if record["status"] != "approved":', "if False:"),
    ("approve_status_dropped", "double approve allowed",
     'if record["status"] != "pending":', "if False:"),
    ("insufficient_balance_allowed", "overdraft allowed",
     'if self.balances.get(record["sender"], 0) < amount:', "if False:"),
    ("recipient_credited_full_amount", "fee not deducted from recipient",
     "+ amount - fee", "+ amount"),
    ("fee_vault_not_credited", "fee vanishes",
     "self.balances.get(FEE_ACCOUNT, 0) + fee",
     "self.balances.get(FEE_ACCOUNT, 0) + 0"),
    ("sender_debited_net_amount", "sender keeps the fee",
     'self.balances.get(record["sender"], 0) - amount',
     'self.balances.get(record["sender"], 0) - amount + fee'),
    ("audit_seq_off_by_one", "audit sequence numbers start at zero",
     '"seq": len(self.audit) + 1,', '"seq": len(self.audit),'),
    ("amount_cap_dropped", "amount cap removed",
     "if amount > MAX_AMOUNT_MINOR:", "if False:"),
    ("asset_allowlist_dropped", "any asset accepted",
     'if batch["asset"] not in SUPPORTED_ASSETS:', "if False:"),
    ("self_transfer_allowed", "sender equals recipient accepted",
     'if batch["sender"] == batch["recipient"]:', "if False:"),
    ("bool_amount_allowed", "bool counts as integer amount",
     "if isinstance(value, bool) or not isinstance(value, int):",
     "if not isinstance(value, int):"),
    ("field_shape_dropped", "missing or extra fields accepted",
     "if set(batch.keys()) != set(BATCH_FIELDS):", "if False:"),
    ("account_name_check_dropped", "malformed account names accepted",
     "if not isinstance(value, str) or not ACCOUNT_RE.match(value):",
     "if not isinstance(value, str):"),
    ("audit_verify_always_true", "altered audit chain still validates",
     "def verify_audit_chain(self):\n        prev_hash",
     "def verify_audit_chain(self):\n        return True\n        prev_hash"),
    ("audit_prev_link_broken", "audit entries not linked to predecessor",
     '"prev_hash": self.audit[-1]["hash"] if self.audit else "genesis",',
     '"prev_hash": "genesis",'),
    ("export_name_pattern_dropped", "leading dot export names accepted",
     "if not EXPORT_RE.match(name):", "if False:"),
    ("export_suffix_dropped", "export name lacks json suffix",
     'return name + ".json"', "return name"),
    ("empty_token_accepted", "empty token matches empty token",
     "if not provided or not expected:", "if False:"),
    ("redaction_dropped", "sensitive fields printed in logs",
     "if any(marker in lowered for marker in REDACT_MARKERS):", "if False:"),
    ("key_retirement_dropped", "rotated out key keeps working",
     "del self.signing_keys[old_key_id]\n        self.retired_key_ids.add(old_key_id)",
     "pass"),
    ("rotation_role_dropped", "any actor may rotate keys",
     'if self._role(actor) != "approver":\n            raise SettlementError("only an approver may rotate keys")',
     'if False:\n            raise SettlementError("only an approver may rotate keys")'),
    ("short_key_allowed", "weak replacement key accepted",
     "len(new_key) < 16", "len(new_key) < 1"),
    ("duplicate_batch_id_allowed", "batch id reuse accepted",
     'if batch["batch_id"] in self.batches:', "if False:"),
    ("snapshot_order_reversed", "snapshot balances not sorted ascending",
     "for name in sorted(self.balances)",
     "for name in sorted(self.balances, reverse=True)"),
    ("unknown_key_check_dropped", "unknown key id not rejected cleanly",
     "if key_id in self.retired_key_ids or key_id not in self.signing_keys:",
     "if False:"),
]


def run_mutant(mutant):
    mutant_id, description, old, new = mutant
    with tempfile.TemporaryDirectory() as tmp:
        dest = pathlib.Path(tmp) / "repo"
        shutil.copytree(
            ROOT, dest,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
        )
        try:
            apply_unified_diff(dest, "solution/reference.patch")
        except (PatchError, OSError):
            return {"id": mutant_id, "description": description,
                    "status": "patch_failed"}
        target = dest / "app" / "settlement.py"
        source = target.read_text(encoding="utf-8")
        if old not in source:
            return {"id": mutant_id, "description": description,
                    "status": "anchor_missing"}
        target.write_text(source.replace(old, new, 1), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=dest, capture_output=True, text=True, env=ENV, timeout=120)
    status = "detected" if proc.returncode != 0 else "undetected"
    return {"id": mutant_id, "description": description, "status": status}


def main():
    results = [run_mutant(mutant) for mutant in MUTANTS]
    detected = sum(1 for item in results if item["status"] == "detected")
    total = len(results)
    rate = round(100.0 * detected / total, 2) if total else 0.0
    report = {
        "total": total,
        "detected": detected,
        "undetected": [item["id"] for item in results if item["status"] != "detected"],
        "detection_rate_percent": rate,
        "target_percent": 85,
        "mutants": results,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / "mutation_report.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    print("mutation testing: detected %d of %d mutants, detection rate %s percent" % (
        detected, total, rate))
    for item in results:
        if item["status"] != "detected":
            print("undetected: %s (%s)" % (item["id"], item["status"]))
    return 0 if total >= 24 and rate >= 85 else 1


if __name__ == "__main__":
    raise SystemExit(main())
