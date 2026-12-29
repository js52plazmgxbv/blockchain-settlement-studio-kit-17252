# Blockchain settlement studio kit

A Harbor style hardening task built around one end to end workflow:
a signed settlement batch is screened for compliance, approved under
separation of duties, settled in integer minor units, and then the
whole state is verified offline with a deterministic digest. The
baseline in `app/` accepts almost anything. The job is to make it
reject invalid signatures, replays, duplicate settlements, blocked accounts,
role violations, float money, and altered audit entries, while the
happy path keeps producing the same receipts.

## Layout

app/ holds the service, the CLI, and synthetic seed data. That is the
only directory copied into the solve container and the only volume
mounted by compose. tests/ holds behavior tests. solution/ holds the
reference patch, a second independent implementation patch, and the
solve script. eval_logs/ holds the verification entrypoint and its
evidence. milestones/ and checkpoints/ record the build stages.

## Try the workflow

python3 app/cli.py verify

That prints the seeded settlement report. On the baseline the fees
and audit head are wrong. After a correct fix the audit chain
validates and repeat runs print identical bytes.

## Verify everything

bash eval_logs/run_verify.sh

The verifier copies the repo into temporary folders and proves four
things with real test runs: the unmodified baseline fails, the
reference patch passes, the alternative implementation passes, and
partial or shortcut patches are rejected. It then runs mutation
testing, milestone checkpoint replay, an SPDX inventory scan, and
the SHA256SUMS manifest check, which runs first, before any log is
regenerated. Runtime logs go to a temporary directory, so a normal
run leaves the checkout byte identical on any Python 3.12 patch
release; the committed logs in eval_logs/ (unmodified_fail.txt,
patched_pass.txt, alt_impl_pass.txt, negative_suite.txt) are only
refreshed by an explicit `python3 eval_logs/verify.py
--update-logs`, after which both SHA256SUMS manifests are
regenerated.

## Container

docker compose build --no-cache
docker compose run --rm settlement

The image is python:3.12-slim-bookworm with only app/ copied in, no
package installation step, no network at runtime, a read only root
filesystem, all capabilities dropped, and a non root user. That keeps
the build reproducible offline once the base image is present.

## Licensing

Original synthetic work under the MIT license. See LICENSING.md for
the full dependency inventory and the training and evaluation grant.
