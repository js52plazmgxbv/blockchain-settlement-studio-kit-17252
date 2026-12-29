"""Reproducible verification for the settlement hardening task.

Copies the repo into temporary folders and runs the real test suite
against the baseline, the reference patch, the alternative patch, and
each negative control patch. Then runs mutation testing, milestone
checkpoint replay, the SPDX inventory scan, and the container static
check.

Two guards keep a clean checkout green on any Python 3.12 patch
release. First, both SHA256SUMS manifests are verified at the very
start of main(), before anything is regenerated, so the check always
covers the committed delivery files exactly as checked out. Second,
every runtime log and report is written to a temporary directory;
the committed files under eval_logs/ are only overwritten when
--update-logs is passed explicitly. Normal verification therefore
leaves the working tree byte identical, even though unittest
traceback formatting can differ between Python patch releases.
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

sys.dont_write_bytecode = True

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


def run_step(script, out_dir):
    env = dict(ENV, EVAL_LOGS_OUT_DIR=str(out_dir))
    proc = subprocess.run([sys.executable, str(LOGS / script)], cwd=ROOT,
                          capture_output=True, text=True, env=env, timeout=600)
    return proc.returncode, proc.stdout + proc.stderr


def check_manifest(manifest):
    """Return (entry_count, ok, bad_paths) for one SHA256SUMS file."""
    if not manifest.is_file():
        return 0, False, [str(manifest.relative_to(ROOT)) + " (missing)"]
    entries = [ln.split(None, 1) for ln in
               manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
    bad = []
    for parts in entries:
        if len(parts) != 2:
            bad.append("malformed line: " + " ".join(parts))
            continue
        rel = parts[1].strip().lstrip("*")
        target = ROOT / rel
        if not target.is_file():
            bad.append(rel + " (missing)")
        elif hashlib.sha256(target.read_bytes()).hexdigest() != parts[0]:
            bad.append(rel)
    return len(entries), bool(entries) and not bad, bad


def verify_manifests_first(update_logs):
    """Check both manifests before any log is regenerated.

    Returns (root_entries, all_ok). In normal mode a mismatch fails
    fast: the checkout itself is not the committed delivery. With
    --update-logs the result is only reported, because refreshing
    committed logs legitimately makes the manifests stale until they
    are regenerated.
    """
    root_entries, root_ok, root_bad = check_manifest(ROOT / "SHA256SUMS")
    print("sha256 manifest check: %d entries, ok=%s" % (
        root_entries, str(root_ok).lower()))
    eval_entries, eval_ok, eval_bad = check_manifest(LOGS / "SHA256SUMS")
    print("eval_logs sha256 manifest check: %d entries, ok=%s" % (
        eval_entries, str(eval_ok).lower()))
    for rel in root_bad + eval_bad:
        print("sha256 manifest mismatch: " + rel)
    return root_entries, root_ok and eval_ok


def run_all(out_dir, update_logs):
    sha_entries, sha_ok = verify_manifests_first(update_logs)
    if not sha_ok and not update_logs:
        print("manifest check failed before log regeneration; "
              "checkout does not match the committed delivery")
        return 1

    results = {}
    nop = scenario("unmodified baseline", None)
    (out_dir / "unmodified_fail.txt").write_text(nop["log"], encoding="utf-8")
    results["nop"] = nop
    print("unmodified baseline: exit %d, %d of %d tests failing" % (
        nop["exit_code"], nop["failures"], nop["total"]))

    ref = scenario("reference patch", "solution/reference.patch")
    (out_dir / "patched_pass.txt").write_text(ref["log"], encoding="utf-8")
    results["ref"] = ref
    print("reference patch: exit %d, %d tests" % (ref["exit_code"], ref["total"]))

    alt = scenario("alternative implementation", "solution/alt_impl.patch")
    (out_dir / "alt_impl_pass.txt").write_text(alt["log"], encoding="utf-8")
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
    (out_dir / "negative_suite.txt").write_text(
        "\n".join(negative_lines) + "\n", encoding="utf-8")

    container_code, container_out = run_step("container_static_check.py", out_dir)
    print(container_out.strip())
    spdx_code, spdx_out = run_step("spdx_scan.py", out_dir)
    print(spdx_out.strip())
    mutation_code, mutation_out = run_step("mutation_runner.py", out_dir)
    print(mutation_out.strip())
    milestone_code, milestone_out = run_step("milestones_replay.py", out_dir)
    print(milestone_out.strip())

    mutation = json.loads((out_dir / "mutation_report.json").read_text(encoding="utf-8"))
    spdx = json.loads((out_dir / "spdx_scan.json").read_text(encoding="utf-8"))
    container = json.loads((out_dir / "container_static_check.json").read_text(encoding="utf-8"))
    milestones = json.loads((out_dir / "milestones_report.json").read_text(encoding="utf-8"))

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
    (out_dir / "verify_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["all_ok"] else 1


def main(argv):
    update_logs = "--update-logs" in argv
    unknown = [arg for arg in argv if arg != "--update-logs"]
    if unknown:
        print("usage: verify.py [--update-logs]")
        return 2
    if update_logs:
        return run_all(LOGS, update_logs=True)
    with tempfile.TemporaryDirectory() as tmp:
        return run_all(pathlib.Path(tmp), update_logs=False)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
