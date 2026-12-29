"""Milestone checkpoint replay.

Reads milestones/DAG.json, proves the graph is acyclic, checks every
checkpoint folder, then replays the functional evidence in order:
baseline fails, reference passes, alternative passes with negative
controls rejected, and the mutation, SPDX, and manifest artifacts
meet their thresholds. Writes milestones_report.json to the output
directory with no timestamps.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Runtime reports go to the caller provided output directory (a
# temporary folder during normal verification); committed logs under
# eval_logs/ are only refreshed with verify.py --update-logs. The
# mutation and SPDX reports are read from that same directory so a
# normal run never depends on or rewrites committed evidence.
OUT = pathlib.Path(os.environ.get("EVAL_LOGS_OUT_DIR") or ROOT / "eval_logs")
ENV = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from apply_patch import PatchError, apply_unified_diff


def acyclic(nodes, edges):
    graph = {node: [] for node in nodes}
    for edge in edges:
        graph[edge["from"]].append(edge["to"])
    state = {}

    def visit(node):
        state[node] = 1
        for nxt in graph.get(node, []):
            if state.get(nxt) == 1:
                return False
            if state.get(nxt, 0) == 0 and not visit(nxt):
                return False
        state[node] = 2
        return True

    return all(visit(node) for node in nodes if state.get(node, 0) == 0)


def suite_result(patch_rel):
    with tempfile.TemporaryDirectory() as tmp:
        dest = pathlib.Path(tmp) / "repo"
        shutil.copytree(
            ROOT, dest,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
        )
        if patch_rel:
            try:
                apply_unified_diff(dest, patch_rel)
            except (PatchError, OSError):
                return False, 0, 0
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=dest, capture_output=True, text=True, env=ENV, timeout=180)
        output = proc.stdout + proc.stderr
        total = int(re.search(r"Ran (\d+) tests", output).group(1))
        failures = 0
        match = re.search(r"FAILED \(([^)]*)\)", output)
        if match:
            failures = sum(int(p.split("=")[1]) for p in match.group(1).split(","))
        return proc.returncode == 0, total, failures


def main():
    dag = json.loads((ROOT / "milestones" / "DAG.json").read_text(encoding="utf-8"))
    nodes = [node["id"] for node in dag["nodes"]]
    graph_ok = acyclic(nodes, dag["edges"])
    checkpoints = {}
    for node in dag["nodes"]:
        folder = ROOT / node.get("checkpoint_dir", node["checkpoint"])
        state_path = folder / "state.json"
        readme_path = folder / "README.md"
        ok = state_path.is_file() and readme_path.is_file()
        if ok:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            ok = state.get("milestone_id") == node["id"] and bool(state.get("exit_criteria"))
        checkpoints[node["id"]] = ok

    nop_ok, total, nop_failures = suite_result(None)
    ref_ok, _, _ = suite_result("solution/reference.patch")
    alt_ok, _, _ = suite_result("solution/alt_impl.patch")
    negative_rejected = 0
    negative_total = 0
    for patch in sorted((ROOT / "eval_logs" / "negative").glob("*.patch")):
        negative_total += 1
        passed, _, _ = suite_result("eval_logs/negative/" + patch.name)
        negative_rejected += 0 if passed else 1

    mutation_path = OUT / "mutation_report.json"
    mutation = json.loads(mutation_path.read_text(encoding="utf-8")) if mutation_path.is_file() else {}
    spdx_path = OUT / "spdx_scan.json"
    spdx = json.loads(spdx_path.read_text(encoding="utf-8")) if spdx_path.is_file() else {}
    manifest_present = (ROOT / "SHA256SUMS").is_file()

    milestones = [
        {"id": "M1", "passed": bool(graph_ok and checkpoints.get("M1") and not nop_ok and nop_failures > 0),
         "evidence": "baseline fails %d of %d tests" % (nop_failures, total)},
        {"id": "M2", "passed": bool(checkpoints.get("M2") and ref_ok),
         "evidence": "reference patch passes %d tests" % total},
        {"id": "M3", "passed": bool(checkpoints.get("M3") and alt_ok and negative_rejected == negative_total and negative_total >= 3),
         "evidence": "alternative passes, %d of %d negative controls rejected" % (negative_rejected, negative_total)},
        {"id": "M4", "passed": bool(checkpoints.get("M4") and mutation.get("detection_rate_percent", 0) >= 85
                                    and spdx.get("copyleft_dependencies") == 0 and manifest_present),
         "evidence": "mutation detection rate %s percent, copyleft %s, manifest present %s" % (
             mutation.get("detection_rate_percent"), spdx.get("copyleft_dependencies"),
             str(manifest_present).lower())},
    ]
    passed = sum(1 for item in milestones if item["passed"])
    report = {
        "dag_acyclic": graph_ok,
        "checkpoints_present": checkpoints,
        "milestones": milestones,
        "passed": passed,
        "total": len(milestones),
        "all_passed": passed == len(milestones),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "milestones_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("milestone replay: %d of %d milestones passed, dag acyclic %s" % (
        passed, len(milestones), str(graph_ok).lower()))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
