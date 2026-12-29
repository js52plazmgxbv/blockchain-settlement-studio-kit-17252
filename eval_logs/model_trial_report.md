# Model trial report

## Setup

The trial ran in isolated temporary copies of this repository inside
the build sandbox, with PYTHONHASHSEED set to 0 and bytecode writing
disabled. Each scenario started from the pristine baseline, applied
at most one patch with the pure Python unified diff applier in
eval_logs/apply_patch.py, and ran the full suite through
`python3 -m unittest discover -s tests -v`. The machine readable
record is eval_logs/model_trial_log.jsonl and the raw suite output
is kept in unmodified_fail.txt, patched_pass.txt, alt_impl_pass.txt,
and negative_suite.txt.

## Results

1. Unmodified baseline: exit 1, with 54 of 69 tests failing. The
   happy path receipts still work, which confirms the baseline is a
   runnable service with weak checks rather than broken code.
2. Reference patch: applied cleanly, exit 0, all 69 tests passed.
3. Alternative implementation: applied cleanly, exit 0, all 69 tests
   passed, even though its audit hashes and fee arithmetic use
   different internal constructions.
4. Negative controls: the hmac only, amount only, compliance only,
   and seed specific patches were each rejected by the suite, with
   48, 49, 52, and 53 failing tests respectively.
5. Mutation testing: 36 semantic mutants of the reference code were
   executed and all 36 were detected, a 100.0 percent detection rate.
6. CLI determinism: the seeded verify workflow printed byte
   identical output across repeat runs and reported a valid audit
   chain with a fee vault balance of 826 minor units.

## Interpretation

The suite separates a correct hardening from partial fixes by a wide
margin, and it does not depend on one implementation shape, since a
structurally different second implementation passes unchanged. The
main residual risk is specification drift: any future API field
would need new tests before the mutation score means anything again.
