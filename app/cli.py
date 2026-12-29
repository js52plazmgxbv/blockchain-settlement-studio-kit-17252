"""Offline deterministic settlement workflow demo.

Usage: python3 cli.py verify
Reads seed.json beside this file, runs submit, approve and settle for
each seeded batch, then prints the sorted state snapshot and digest.
No network, clock, or randomness is involved, so repeated runs on the
same code print byte identical output.
"""

import json
import pathlib
import sys

from settlement import SettlementEngine, sign_payload


def run_verify(seed_path=None):
    path = pathlib.Path(seed_path) if seed_path else pathlib.Path(__file__).with_name("seed.json")
    seed = json.loads(path.read_text(encoding="utf-8"))
    key = seed["signing_material"].encode("utf-8")
    engine = SettlementEngine(
        signing_keys={seed["signing_key_id"]: key},
        blocked_accounts=seed["blocked_accounts"],
        roles=seed["roles"],
        balances=seed["balances"],
        fee_bps=seed["fee_bps"],
    )
    receipts = []
    for batch in seed["batches"]:
        signature = sign_payload(key, batch)
        engine.submit(batch, signature, seed["signing_key_id"], "ops_mina")
        engine.approve(batch["batch_id"], "risk_omar")
        receipts.append(engine.settle(batch["batch_id"], "ops_mina"))
    report = {
        "audit_chain_valid": engine.verify_audit_chain(),
        "receipts": receipts,
        "snapshot": engine.snapshot(),
        "state_digest": engine.state_digest(),
    }
    return report


def main(argv):
    if len(argv) != 2 or argv[1] != "verify":
        print("usage: python3 cli.py verify", file=sys.stderr)
        return 2
    print(json.dumps(run_verify(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
