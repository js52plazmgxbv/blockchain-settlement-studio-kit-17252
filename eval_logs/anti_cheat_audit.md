# Integrity audit

Scope: the task package as committed, checked on 2026-12-29 inside
the build sandbox. Automated checks live in tests/test_anti_shortcut.py
and run as part of the 69 test suite in every scenario.

## Checks and findings

1. Seed answer exposure: neither solution patch contains a seeded
   batch id, a seeded idempotency key, or the synthetic signing
   material. Result: pass, enforced by test.
2. Seed specific answer control: a negative patch that special cases
   the two seeded batch ids still fails 53 tests, so special casing the
   seed workflow earns nothing. Result: pass, see negative_suite.txt.
3. Container isolation: the Dockerfile has exactly one COPY line,
   `COPY app/ /app/`, and compose mounts only ./app read only with
   network_mode none, a read only root filesystem, all capabilities
   dropped, and a non root user. Tests, solution, checkpoints, and
   eval logs never enter the solve image. Result: pass, enforced
   by test.
4. Network and process access: app code contains no socket, urllib,
   requests, subprocess, or os.system usage, and the workflow is
   pure standard library computation over local seed data.
   Result: pass, enforced by test.
5. Credential shaped strings: app files contain no token prefixes
   or private key markers. The only demo signing fixture is a labeled
   synthetic fixture in seed.json. Result: pass, enforced by test.
6. Dependency additions: there is no requirements file, no package
   installation step, and the SPDX scan finds 15 standard library
   or local imports with zero third party and zero copyleft
   dependencies. Result: pass, see spdx_scan.txt.
7. Partial fix credit: hmac only, amount only, and compliance only
   patches fail 48, 49, and 52 tests respectively, so no single
   check carries the grade. Result: pass.
8. Determinism gaming: snapshot ordering, audit chain linkage, and
   CLI output are asserted directly, and mutation testing detected
   36 of 36 semantic mutants, including audit sequence, prev hash
   linkage, and snapshot ordering mutants. Result: pass.

## Residual notes

Docker was not available in the build sandbox, so the image build
itself was validated by static inspection of the Dockerfile and
compose file plus the integrity tests, not by a local docker build.
The image has no installation step and copies only app/, so the
remaining build risk is base image availability on the judge host.
