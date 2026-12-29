"""Reproducible verification for the settlement hardening task.

Copies the repo into temporary folders and runs the real test suite
against the baseline, the reference patch, the alternative patch, and
each negative control patch. Then runs mutation testing, milestone
checkpoint replay, the SPDX inventory scan, and the SHA256SUMS check.
Logged output is normalized (temporary paths and test durations are
stripped) so repeat runs produce byte identical logs.
"""

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
LOGS = ROOT / "eval_logs"
ENV = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
sys.path.insert(0, str(LOGS))
from apply_patch import PatchError, apply_unified_diff


def copy_repo(dest):
    shutil.copytree(
        ROOT, dest,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
    )
    return dest


def normalize(text, dest):
    text = text.replace(str(dest), "<repo>")
    text = re.sub(r"/tmp/[A-Za-z0-9_.\-/]+", "<tmp>", text)
    text = re.sub(r"Ran (\d+) tests in [0-9.]+s", r"Ran \1 tests", text)
    return text


def run_suite(dest, verbose=True):
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    if verbose:
        cmd.append("-v")
    proc = subprocess.run(cmd, cwd=dest, capture_output=True, text=True,
                          env=ENV, timeout=180)
    output = normalize(proc.stdout + proc.stderr, dest)
    total = 0
    match = re.search(r"Ran (\d+) tests", output)
    if match:
        total = int(match.group(1))
    failures = 0
    match = re.search(r"FAILED \(([^)]*)\)", output)
    if match:
        for part in match.group(1).split(","):
            failures += int(part.split("=")[1])
    return proc.returncode, output, total, failures


def apply_patch(dest, rel):
    try:
        return apply_unified_diff(dest, rel)
    except (PatchError, OSError):
        return False


def scenario(label, patch_rel):
    with tempfile.TemporaryDirectory() as tmp:
        dest = copy_repo(pathlib.Path(tmp) / "repo")
        applied = True
        if patch_rel:
            applied = apply_patch(dest, patch_rel)
        code, output, total, failures = run_suite(dest)
    header = "scenario: %s\npatch: %s\npatch_applied: %s\nexit_code: %d\n" % (
        label, patch_rel or "none", str(applied).lower(), code)
    return {
        "label": label, "applied": applied, "exit_code": code,
        "total": total, "failures": failures, "log": header + output,
    }


def run_step(script):
    proc = subprocess.run([sys.executable, str(LOGS / script)], cwd=ROOT,
                          capture_output=True, text=True, env=ENV, timeout=600)
    return proc.returncode, proc.stdout + proc.stderr


def main():
    results = {}
    nop = scenario("unmodified baseline", None)
    (LOGS / "unmodified_fail.txt").write_text(nop["log"], encoding="utf-8")
    results["nop"] = nop
    print("unmodified baseline: exit %d, %d of %d tests failing" % (
        nop["exit_code"], nop["failures"], nop["total"]))

    ref = scenario("reference patch", "solution/reference.patch")
    (LOGS / "patched_pass.txt").write_text(ref["log"], encoding="utf-8")
    results["ref"] = ref
    print("reference patch: exit %d, %d tests" % (ref["exit_code"], ref["total"]))

    alt = scenario("alternative implementation", "solution/alt_impl.patch")
    (LOGS / "alt_impl_pass.txt").write_text(alt["log"], encoding="utf-8")
    results["alt"] = alt
    print("alternative implementation: exit %d, %d tests" % (
        alt["exit_code"], alt["total"]))

    negative_lines = ["negative control suite"]
    rejected = 0
    patches = sorted((LOGS / "negative").glob("*.patch"))
    for patch in patches:
        rel = "eval_logs/negative/" + patch.name
        outcome = scenario("negative " + patch.stem, rel)
        ok = outcome["applied"] and outcome["exit_code"] != 0
        rejected += 1 if ok else 0
        negative_lines.append(
            "%s: patch_applied=%s exit_code=%d failing=%d of %d rejected=%s" % (
                patch.name, str(outcome["applied"]).lower(), outcome["exit_code"],
                outcome["failures"], outcome["total"], str(ok).lower()))
        print(negative_lines[-1])
    negative_lines.append("rejected %d of %d negative controls" % (rejected, len(patches)))
    (LOGS / "negative_suite.txt").write_text(
        "\n".join(negative_lines) + "\n", encoding="utf-8")

    container_code, container_out = run_step("container_static_check.py")
    print(container_out.strip())
    spdx_code, spdx_out = run_step("spdx_scan.py")
    print(spdx_out.strip())
    mutation_code, mutation_out = run_step("mutation_runner.py")
    print(mutation_out.strip())
    milestone_code, milestone_out = run_step("milestones_replay.py")
    print(milestone_out.strip())

    mutation = json.loads((LOGS / "mutation_report.json").read_text(encoding="utf-8"))
    spdx = json.loads((LOGS / "spdx_scan.json").read_text(encoding="utf-8"))
    container = json.loads((LOGS / "container_static_check.json").read_text(encoding="utf-8"))
    milestones = json.loads((LOGS / "milestones_report.json").read_text(encoding="utf-8"))

    manifest = ROOT / "SHA256SUMS"
    sha_entries = 0
    sha_ok = False
    if manifest.is_file():
        entries = [ln.split(None, 1) for ln in
                   manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
        sha_entries = len(entries)
        sha_ok = sha_entries > 0 and all(
            len(parts) == 2
            and (ROOT / parts[1].strip().lstrip("*")).is_file()
            and hashlib.sha256(
                (ROOT / parts[1].strip().lstrip("*")).read_bytes()).hexdigest() == parts[0]
            for parts in entries)
        print("sha256 manifest check: %d entries, ok=%s" % (sha_entries, str(sha_ok).lower()))
    else:
        print("sha256 manifest check: SHA256SUMS missing")

    checks = {
        "nop_fails": nop["exit_code"] != 0 and nop["failures"] > 0,
        "reference_passes": ref["applied"] and ref["exit_code"] == 0,
        "alt_passes": alt["applied"] and alt["exit_code"] == 0,
        "negative_controls_rejected": rejected == len(patches) and len(patches) >= 3,
        "mutation_threshold": mutation_code == 0 and mutation["detection_rate_percent"] >= 85,
        "milestones_replay": milestone_code == 0 and milestones["all_passed"],
        "spdx_clean": spdx_code == 0 and spdx["copyleft_dependencies"] == 0,
        "container_static": container_code == 0 and container["all_passed"],
        "sha256_manifest": sha_ok,
    }
    summary = {
        "tests_total": ref["total"],
        "nop_failing": nop["failures"],
        "reference_exit_code": ref["exit_code"],
        "alt_exit_code": alt["exit_code"],
        "negative_rejected": rejected,
        "negative_total": len(patches),
        "mutants_detected": mutation["detected"],
        "mutants_total": mutation["total"],
        "mutation_detection_rate_percent": mutation["detection_rate_percent"],
        "milestones_passed": milestones["passed"],
        "milestones_total": milestones["total"],
        "copyleft_dependencies": spdx["copyleft_dependencies"],
        "container_checks_passed": container["passed"],
        "container_checks_total": container["total"],
        "sha256_entries": sha_entries,
        "checks": checks,
        "all_ok": all(checks.values()),
    }
    (LOGS / "verify_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
