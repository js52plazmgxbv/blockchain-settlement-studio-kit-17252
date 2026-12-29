"""Blockchain settlement intake service, baseline version.

This module is the intentionally weak starting point for the hardening
task. The public API shape is final. The checks behind it are not.
All data handled here is synthetic and local to the process.
"""

import hashlib
import hmac
import json

MAX_AMOUNT_MINOR = 10 ** 15
SUPPORTED_ASSETS = ("USDC", "USDT", "USD", "EUR")
FEE_ACCOUNT = "fee_vault"
BATCH_FIELDS = (
    "batch_id",
    "sender",
    "recipient",
    "amount_minor",
    "asset",
    "nonce",
    "idempotency_key",
)


class SettlementError(ValueError):
    """Raised when a settlement request is rejected."""


def canonical_payload(batch):
    """Return the deterministic bytes that a signature covers."""
    payload = {field: batch.get(field) for field in BATCH_FIELDS}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_payload(key, batch):
    """Return the hex HMAC SHA256 signature for a batch."""
    return hmac.new(key, canonical_payload(batch), hashlib.sha256).hexdigest()


def compute_fee(amount_minor, fee_bps):
    """Return the settlement fee in minor units."""
    return int(amount_minor * fee_bps / 10000)


def safe_export_name(name):
    """Return a file name for an exported settlement report."""
    return name


def verify_api_token(provided, expected):
    """Return True when the presented token matches the expected one."""
    return provided == expected


def redact_record(record):
    """Return a copy of a log record that is safe to print."""
    return dict(record)


class SettlementEngine:
    """In memory settlement workflow: submit, approve, settle, audit."""

    def __init__(self, signing_keys=None, blocked_accounts=None, roles=None,
                 balances=None, fee_bps=25):
        self.signing_keys = dict(signing_keys or {})
        self.blocked_accounts = set(blocked_accounts or ())
        self.roles = dict(roles or {})
        self.balances = dict(balances or {})
        self.fee_bps = fee_bps
        self.batches = {}
        self.audit = []

    def _audit(self, event, batch_id, actor, amount_minor):
        entry = {
            "seq": len(self.audit) + 1,
            "event": event,
            "batch_id": batch_id,
            "actor": actor,
            "amount_minor": amount_minor,
            "prev_hash": "",
            "hash": "",
        }
        self.audit.append(entry)
        return entry

    def _receipt(self, record, duplicate=False):
        return {
            "batch_id": record["batch_id"],
            "status": record["status"],
            "sender": record["sender"],
            "recipient": record["recipient"],
            "amount_minor": record["amount_minor"],
            "fee_minor": record["fee_minor"],
            "asset": record["asset"],
            "duplicate": duplicate,
        }

    def submit(self, batch, signature, key_id, actor):
        """Accept a signed settlement batch and return its receipt."""
        record = {field: batch.get(field) for field in BATCH_FIELDS}
        record["status"] = "pending"
        record["submitter"] = actor
        record["fee_minor"] = compute_fee(record["amount_minor"], self.fee_bps)
        self.batches[record["batch_id"]] = record
        self._audit("submitted", record["batch_id"], actor, record["amount_minor"])
        return self._receipt(record)

    def approve(self, batch_id, actor):
        """Approve a pending batch."""
        record = self.batches.get(batch_id)
        if record is None:
            raise SettlementError("unknown batch")
        record["status"] = "approved"
        self._audit("approved", batch_id, actor, record["amount_minor"])
        return self._receipt(record)

    def settle(self, batch_id, actor):
        """Move funds for an approved batch."""
        record = self.batches.get(batch_id)
        if record is None:
            raise SettlementError("unknown batch")
        amount = record["amount_minor"]
        fee = record["fee_minor"]
        self.balances[record["sender"]] = self.balances.get(record["sender"], 0) - amount
        self.balances[record["recipient"]] = (
            self.balances.get(record["recipient"], 0) + amount - fee
        )
        self.balances[FEE_ACCOUNT] = self.balances.get(FEE_ACCOUNT, 0) + fee
        record["status"] = "settled"
        self._audit("settled", batch_id, actor, amount)
        return self._receipt(record)

    def get_batch(self, batch_id):
        record = self.batches.get(batch_id)
        if record is None:
            raise SettlementError("unknown batch")
        return dict(record)

    def balance(self, account):
        return self.balances.get(account, 0)

    def rotate_key(self, old_key_id, new_key_id, new_key, actor):
        """Add a replacement signing key."""
        self.signing_keys[new_key_id] = new_key
        self._audit("key_rotated", "", actor, 0)
        return {"active_key_id": new_key_id, "retired_key_id": old_key_id}

    def export_name(self, name):
        return safe_export_name(name)

    def audit_entries(self):
        return [dict(entry) for entry in self.audit]

    def verify_audit_chain(self):
        return True

    def snapshot(self):
        return {
            "balances": {name: self.balances[name] for name in sorted(self.balances)},
            "batches": {
                name: self.batches[name]["status"] for name in sorted(self.batches)
            },
            "audit_head": self.audit[-1]["hash"] if self.audit else "",
            "audit_len": len(self.audit),
            "fee_bps": self.fee_bps,
        }

    def state_digest(self):
        raw = json.dumps(self.snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
