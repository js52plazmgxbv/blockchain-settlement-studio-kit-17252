"""Behavior tests for the settlement hardening task.

Tests exercise only the documented public API. They import the module
from app/ by path so the same suite runs in a plain checkout, in a
temporary patched copy, and inside mutation sandboxes.
"""

import itertools
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))

import settlement
from settlement import (
    FEE_ACCOUNT,
    MAX_AMOUNT_MINOR,
    SettlementEngine,
    SettlementError,
    canonical_payload,
    compute_fee,
    redact_record,
    safe_export_name,
    sign_payload,
    verify_api_token,
)

KEY = b"synthetic-test-signing-material-42"
KEY_ID = "test-key-1"


class EngineCase(unittest.TestCase):
    def setUp(self):
        self.counter = itertools.count(1)
        self.engine = SettlementEngine(
            signing_keys={KEY_ID: KEY},
            blocked_accounts={"screened_wallet_x"},
            roles={
                "ops_mina": "operator",
                "ops_noah": "operator",
                "risk_omar": "approver",
                "audit_pia": "auditor",
                "view_quinn": "viewer",
            },
            balances={"treasury_a": 1000000, "treasury_b": 500000, "merchant_c": 1000},
            fee_bps=25,
        )

    def batch(self, **overrides):
        n = next(self.counter)
        data = {
            "batch_id": "batch-%03d" % n,
            "sender": "treasury_a",
            "recipient": "merchant_c",
            "amount_minor": 100000,
            "asset": "USDC",
            "nonce": n,
            "idempotency_key": "idem-%03d" % n,
        }
        data.update(overrides)
        return data

    def submit(self, batch=None, actor="ops_mina", key=KEY, key_id=KEY_ID, signature=None):
        batch = batch if batch is not None else self.batch()
        sig = signature if signature is not None else sign_payload(key, batch)
        return self.engine.submit(batch, sig, key_id, actor)

    def settle_happy(self, batch=None):
        batch = batch if batch is not None else self.batch()
        self.submit(batch)
        self.engine.approve(batch["batch_id"], "risk_omar")
        return self.engine.settle(batch["batch_id"], "ops_mina")


class HappyPathTests(EngineCase):
    def test_full_workflow_moves_money_once(self):
        receipt = self.settle_happy()
        self.assertEqual(receipt["status"], "settled")
        self.assertEqual(receipt["fee_minor"], 250)
        self.assertEqual(self.engine.balance("treasury_a"), 900000)
        self.assertEqual(self.engine.balance("merchant_c"), 1000 + 99750)
        self.assertEqual(self.engine.balance(FEE_ACCOUNT), 250)

    def test_receipt_shape(self):
        receipt = self.submit()
        self.assertEqual(
            sorted(receipt),
            ["amount_minor", "asset", "batch_id", "duplicate", "fee_minor",
             "recipient", "sender", "status"],
        )
        self.assertEqual(receipt["status"], "pending")
        self.assertFalse(receipt["duplicate"])

    def test_canonical_payload_is_order_independent(self):
        batch = self.batch()
        shuffled = dict(reversed(list(batch.items())))
        self.assertEqual(canonical_payload(batch), canonical_payload(shuffled))

    def test_snapshot_and_digest_are_deterministic(self):
        self.settle_happy()
        snap = self.engine.snapshot()
        self.assertEqual(list(snap["balances"]), sorted(snap["balances"]))
        self.assertEqual(snap["audit_len"], 3)
        self.assertTrue(snap["audit_head"])
        self.assertEqual(self.engine.state_digest(), self.engine.state_digest())
        self.assertEqual(len(self.engine.state_digest()), 64)

    def test_cli_seed_workflow_is_deterministic(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
        import cli
        first = cli.run_verify()
        second = cli.run_verify()
        self.assertEqual(first, second)
        self.assertTrue(first["audit_chain_valid"])
        self.assertEqual(first["snapshot"]["balances"]["fee_vault"], 826)
        self.assertEqual(first["snapshot"]["balances"]["merchant_c"], 289375)


class SignatureTests(EngineCase):
    def test_invalid_signature_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(signature="0" * 64)

    def test_signature_for_other_amount_rejected(self):
        batch = self.batch()
        sig = sign_payload(KEY, self.batch(amount_minor=5))
        with self.assertRaises(SettlementError):
            self.submit(batch, signature=sig)

    def test_wrong_key_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(key=b"untrusted-demo-material-000")

    def test_unknown_key_id_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(key_id="no-such-key")

    def test_empty_signature_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(signature="")

    def test_rejected_submit_leaves_no_trace(self):
        before = self.engine.snapshot()
        with self.assertRaises(SettlementError):
            self.submit(signature="f" * 64)
        self.assertEqual(self.engine.snapshot(), before)


class ReplayAndIdempotencyTests(EngineCase):
    def test_nonce_replay_with_new_batch_rejected(self):
        first = self.batch(nonce=7)
        self.submit(first)
        second = self.batch(nonce=7)
        with self.assertRaises(SettlementError):
            self.submit(second)

    def test_nonce_going_backwards_rejected(self):
        self.submit(self.batch(nonce=9))
        with self.assertRaises(SettlementError):
            self.submit(self.batch(nonce=3))

    def test_nonce_is_scoped_per_sender(self):
        self.submit(self.batch(nonce=4))
        other = self.batch(sender="treasury_b", recipient="merchant_c", nonce=4)
        receipt = self.submit(other)
        self.assertEqual(receipt["status"], "pending")

    def test_idempotent_resubmit_returns_duplicate(self):
        batch = self.batch()
        first = self.submit(batch)
        again = self.submit(dict(batch))
        self.assertFalse(first["duplicate"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["batch_id"], first["batch_id"])
        self.assertEqual(self.engine.snapshot()["audit_len"], 1)

    def test_idempotent_resubmit_after_settle_moves_no_funds(self):
        batch = self.batch()
        self.settle_happy(batch)
        balance = self.engine.balance("merchant_c")
        again = self.submit(dict(batch))
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["status"], "settled")
        self.assertEqual(self.engine.balance("merchant_c"), balance)

    def test_idempotency_key_reuse_with_different_batch_rejected(self):
        batch = self.batch()
        self.submit(batch)
        changed = self.batch(
            amount_minor=999, idempotency_key=batch["idempotency_key"], nonce=50)
        with self.assertRaises(SettlementError):
            self.submit(changed)

    def test_duplicate_batch_id_rejected(self):
        batch = self.batch()
        self.submit(batch)
        other = self.batch(batch_id=batch["batch_id"], nonce=60)
        with self.assertRaises(SettlementError):
            self.submit(other)


class ValidationTests(EngineCase):
    def test_negative_amount_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor=-100))

    def test_zero_amount_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor=0))

    def test_float_amount_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor=100.5))

    def test_bool_amount_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor=True))

    def test_string_amount_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor="1000"))

    def test_amount_above_cap_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(amount_minor=MAX_AMOUNT_MINOR + 1))

    def test_unsupported_asset_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(asset="DOGE"))

    def test_sender_equals_recipient_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(recipient="treasury_a"))

    def test_bad_account_name_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(sender="Treasury A!"))

    def test_missing_field_rejected(self):
        batch = self.batch()
        del batch["nonce"]
        with self.assertRaises(SettlementError):
            self.submit(batch)

    def test_unknown_field_rejected(self):
        batch = self.batch()
        batch["fee_bps"] = 0
        with self.assertRaises(SettlementError):
            self.submit(batch)

    def test_non_positive_nonce_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(nonce=0))

    def test_float_nonce_rejected(self):
        with self.assertRaises(SettlementError):
            self.submit(self.batch(nonce=1.5))


class ComplianceAndRoleTests(EngineCase):
    def test_blocked_sender_rejected(self):
        batch = self.batch(sender="screened_wallet_x", recipient="merchant_c")
        with self.assertRaises(SettlementError):
            self.submit(batch)

    def test_blocked_recipient_rejected(self):
        batch = self.batch(recipient="screened_wallet_x")
        with self.assertRaises(SettlementError):
            self.submit(batch)

    def test_viewer_cannot_submit(self):
        with self.assertRaises(SettlementError):
            self.submit(actor="view_quinn")

    def test_auditor_cannot_submit(self):
        with self.assertRaises(SettlementError):
            self.submit(actor="audit_pia")

    def test_unknown_actor_cannot_submit(self):
        with self.assertRaises(SettlementError):
            self.submit(actor="unknown_actor")

    def test_operator_cannot_approve(self):
        batch = self.batch()
        self.submit(batch)
        with self.assertRaises(SettlementError):
            self.engine.approve(batch["batch_id"], "ops_noah")

    def test_approver_cannot_submit(self):
        with self.assertRaises(SettlementError):
            self.submit(actor="risk_omar")

    def test_approver_must_differ_from_submitter(self):
        batch = self.batch()
        self.submit(batch)
        self.engine.roles["ops_mina"] = "approver"
        with self.assertRaises(SettlementError):
            self.engine.approve(batch["batch_id"], "ops_mina")

    def test_auditor_cannot_settle(self):
        batch = self.batch()
        self.submit(batch)
        self.engine.approve(batch["batch_id"], "risk_omar")
        with self.assertRaises(SettlementError):
            self.engine.settle(batch["batch_id"], "audit_pia")

    def test_unknown_batch_rejected(self):
        with self.assertRaises(SettlementError):
            self.engine.approve("missing-batch", "risk_omar")
        with self.assertRaises(SettlementError):
            self.engine.get_batch("missing-batch")


class StateMachineAndMoneyTests(EngineCase):
    def test_settle_before_approve_rejected(self):
        batch = self.batch()
        self.submit(batch)
        with self.assertRaises(SettlementError):
            self.engine.settle(batch["batch_id"], "ops_mina")
        self.assertEqual(self.engine.balance("treasury_a"), 1000000)

    def test_double_settle_rejected_and_funds_move_once(self):
        batch = self.batch()
        self.settle_happy(batch)
        with self.assertRaises(SettlementError):
            self.engine.settle(batch["batch_id"], "ops_mina")
        self.assertEqual(self.engine.balance("treasury_a"), 900000)

    def test_double_approve_rejected(self):
        batch = self.batch()
        self.submit(batch)
        self.engine.approve(batch["batch_id"], "risk_omar")
        with self.assertRaises(SettlementError):
            self.engine.approve(batch["batch_id"], "risk_omar")

    def test_insufficient_balance_rejected_without_changes(self):
        batch = self.batch(amount_minor=2000000)
        self.submit(batch)
        self.engine.approve(batch["batch_id"], "risk_omar")
        before = self.engine.snapshot()
        with self.assertRaises(SettlementError):
            self.engine.settle(batch["batch_id"], "ops_mina")
        after = self.engine.snapshot()
        self.assertEqual(after["balances"], before["balances"])
        self.assertEqual(after["batches"], before["batches"])

    def test_exact_balance_settles_to_zero(self):
        batch = self.batch(amount_minor=1000000)
        self.settle_happy(batch)
        self.assertEqual(self.engine.balance("treasury_a"), 0)

    def test_fee_rounds_up_to_next_minor_unit(self):
        self.assertEqual(compute_fee(80001, 25), 201)
        self.assertEqual(compute_fee(1, 25), 1)
        self.assertEqual(compute_fee(100000, 25), 250)
        self.assertEqual(compute_fee(9999, 100), 100)

    def test_fee_rejects_float_inputs(self):
        with self.assertRaises(SettlementError):
            compute_fee(100.0, 25)
        with self.assertRaises(SettlementError):
            compute_fee(100, 2.5)

    def test_zero_fee_engine_credits_full_amount(self):
        engine = SettlementEngine(
            signing_keys={KEY_ID: KEY},
            roles={"ops_mina": "operator", "risk_omar": "approver"},
            balances={"treasury_a": 5000},
            fee_bps=0,
        )
        batch = self.batch(amount_minor=5000)
        engine.submit(batch, sign_payload(KEY, batch), KEY_ID, "ops_mina")
        engine.approve(batch["batch_id"], "risk_omar")
        engine.settle(batch["batch_id"], "ops_mina")
        self.assertEqual(engine.balance("merchant_c"), 5000)
        self.assertEqual(engine.balance(FEE_ACCOUNT), 0)


class AuditAndRotationTests(EngineCase):
    def test_audit_chain_links_entries(self):
        self.settle_happy()
        entries = self.engine.audit_entries()
        self.assertEqual([e["event"] for e in entries],
                         ["submitted", "approved", "settled"])
        self.assertEqual(entries[0]["prev_hash"], "genesis")
        self.assertEqual(entries[1]["prev_hash"], entries[0]["hash"])
        self.assertEqual(entries[2]["prev_hash"], entries[1]["hash"])
        self.assertTrue(self.engine.verify_audit_chain())

    def test_altered_audit_amount_breaks_chain(self):
        self.settle_happy()
        self.engine.audit[0]["amount_minor"] = 1
        self.assertFalse(self.engine.verify_audit_chain())

    def test_altered_audit_actor_breaks_chain(self):
        self.settle_happy()
        self.engine.audit[1]["actor"] = "unknown_actor"
        self.assertFalse(self.engine.verify_audit_chain())

    def test_audit_entries_are_copies(self):
        self.settle_happy()
        entries = self.engine.audit_entries()
        entries[0]["amount_minor"] = 1
        self.assertTrue(self.engine.verify_audit_chain())

    def test_key_rotation_retires_old_key(self):
        new_key = b"rotated-synthetic-material-987654"
        result = self.engine.rotate_key(KEY_ID, "test-key-2", new_key, "risk_omar")
        self.assertEqual(result["active_key_id"], "test-key-2")
        with self.assertRaises(SettlementError):
            self.submit()
        receipt = self.submit(key=new_key, key_id="test-key-2")
        self.assertEqual(receipt["status"], "pending")

    def test_rotation_requires_approver(self):
        with self.assertRaises(SettlementError):
            self.engine.rotate_key(KEY_ID, "test-key-2",
                                   b"rotated-synthetic-material-987654", "ops_mina")

    def test_rotation_rejects_short_key(self):
        with self.assertRaises(SettlementError):
            self.engine.rotate_key(KEY_ID, "test-key-2", b"short", "risk_omar")

    def test_rotation_rejects_reused_key_id(self):
        with self.assertRaises(SettlementError):
            self.engine.rotate_key(KEY_ID, KEY_ID,
                                   b"rotated-synthetic-material-987654", "risk_omar")

    def test_rotation_rejects_unknown_old_key(self):
        with self.assertRaises(SettlementError):
            self.engine.rotate_key("ghost-key", "test-key-2",
                                   b"rotated-synthetic-material-987654", "risk_omar")


class ExportTokenRedactTests(EngineCase):
    def test_export_name_adds_json_suffix(self):
        self.assertEqual(safe_export_name("daily-report"), "daily-report.json")
        self.assertEqual(safe_export_name("daily-report.json"), "daily-report.json")
        self.assertEqual(self.engine.export_name("q1_settlement"), "q1_settlement.json")

    def test_export_name_rejects_traversal(self):
        for bad in ("../etc/passwd", "a/b", "a\\b", "/abs/path", "..", ".hidden", ""):
            with self.assertRaises(SettlementError, msg=bad):
                safe_export_name(bad)

    def test_token_check(self):
        self.assertTrue(verify_api_token("abc123", "abc123"))
        self.assertFalse(verify_api_token("abc123", "abc124"))
        self.assertFalse(verify_api_token("", ""))
        self.assertFalse(verify_api_token("", "abc123"))
        self.assertFalse(verify_api_token(None, "abc123"))

    def test_redact_masks_sensitive_fields_only(self):
        record = {
            "batch_id": "batch-001",
            "api_token": "tok-value",
            "client_secret": "sec-value",
            "signature": "sig-value",
            "amount_minor": 42,
        }
        cleaned = redact_record(record)
        self.assertEqual(cleaned["batch_id"], "batch-001")
        self.assertEqual(cleaned["amount_minor"], 42)
        self.assertEqual(cleaned["api_token"], "***")
        self.assertEqual(cleaned["client_secret"], "***")
        self.assertEqual(cleaned["signature"], "***")
        self.assertEqual(record["api_token"], "tok-value")


if __name__ == "__main__":
    unittest.main()
