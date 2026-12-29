# Blockchain settlement hardening

You are given a small synthetic settlement intake service in `app/`.
The end to end workflow is batch intake, signature checking, approval,
settlement, and offline state verification through `app/cli.py verify`.
The public API in `app/settlement.py` is fixed. The checks behind it
are weak on purpose. Harden the implementation without changing the
API shape, the receipt shape, or the snapshot shape. Use only the
Python standard library. Work offline. All seed data is synthetic.

## API contract

Exports: `SettlementError`, `SettlementEngine`, `canonical_payload`,
`sign_payload`, `compute_fee`, `safe_export_name`, `verify_api_token`,
`redact_record`, `MAX_AMOUNT_MINOR`, `SUPPORTED_ASSETS`, `FEE_ACCOUNT`.

A batch is a dict with exactly these fields: `batch_id`, `sender`,
`recipient`, `amount_minor`, `asset`, `nonce`, `idempotency_key`.
Missing fields and unknown fields are rejected. Account names match
lowercase letters, digits, underscore, dot, or hyphen, 3 to 32 chars.
Sender and recipient must differ. Supported assets are USDC, USDT,
USD, and EUR. `amount_minor` is an integer count of minor units,
never a float, bool, or string, greater than zero and at most
`MAX_AMOUNT_MINOR`. `nonce` is a positive integer.

## Required behavior

1. Signature: `submit` verifies the hex HMAC SHA256 signature over
   `canonical_payload(batch)` with the named active signing key,
   using a constant time comparison. Unknown or retired key ids and
   bad signatures are rejected.
2. Replay and idempotency: nonces strictly increase per sender.
   Reusing an idempotency key with the identical batch returns the
   original receipt with `duplicate` set to true and moves no funds.
   Reusing the key with a different batch is rejected.
3. Compliance: a blocked sender or recipient is rejected at intake.
4. Roles: only an operator may submit. Only an approver may approve,
   and the approver must differ from the submitter. Only an operator
   or approver may settle. Auditors and viewers are read only.
5. State machine: approve requires status pending. Settle requires
   status approved. Settling twice is rejected, so funds move once.
6. Money: fees use integer arithmetic only. `compute_fee` returns
   the ceiling of amount times fee_bps divided by 10000. On settle
   the sender is debited the full amount, the recipient receives the
   amount minus the fee, and `fee_vault` receives the fee. A settle
   that would overdraw the sender is rejected and changes nothing.
7. Audit chain: every submit, approve, settle, and key rotation
   appends an entry with `seq`, `event`, `batch_id`, `actor`,
   `amount_minor`, `prev_hash`, and `hash`, where each hash covers
   the previous hash and the entry content. `verify_audit_chain`
   returns false after any entry is altered with.
8. Key rotation: only an approver may rotate. The old key must be
   active, the new key id must be unused, and the new key must be
   at least 16 bytes. After rotation the old key no longer verifies.
9. Export names: `safe_export_name` rejects empty names, path
   separators, parent references, absolute paths, and leading dots.
   A plain name gains a `.json` suffix when it lacks one.
10. Tokens and logs: `verify_api_token` rejects empty values and
    compares in constant time. `redact_record` masks values whose
    key names mention secret, token, or signature, and leaves other
    fields untouched without mutating the input.
11. Determinism: `snapshot` is sorted and stable, and
    `state_digest` is the SHA256 of its canonical JSON form. The
    CLI verify command prints byte identical output on repeat runs.

Every rejection raises `SettlementError` and leaves balances, batch
status, and the audit chain unchanged, apart from the duplicate
idempotency case which returns the stored receipt.

## Out of scope

No network calls, no database, no third party packages, no real
accounts or private account data. Keep the change inside `app/`.
