"""Static container contract check.

Docker is not assumed on the verification host, so this script
asserts every property the image and compose file are supposed to
have: a pinned base image, a single COPY of app/, a non root user,
no package installation, no runtime network, a read only root
filesystem, dropped capabilities, and a dockerignore that keeps
tests, solution, checkpoints, milestones, and eval logs out of the
build context. Output is deterministic.
"""

import json
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Runtime reports go to the caller provided output directory (a
# temporary folder during normal verification); committed logs under
# eval_logs/ are only refreshed with verify.py --update-logs.
OUT = pathlib.Path(os.environ.get("EVAL_LOGS_OUT_DIR") or ROOT / "eval_logs")


def main():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    copy_lines = [ln for ln in dockerfile.splitlines() if ln.startswith("COPY")]
    checks = {
        "base_image_pinned": "FROM python:3.12-slim-bookworm" in dockerfile,
        "single_copy_of_app": copy_lines == ["COPY app/ /app/"],
        "non_root_user": "\nUSER 10001" in dockerfile,
        "no_package_install": all(
            step not in dockerfile for step in ("pip install", "apt-get", "apk add")),
        "compose_network_none": "network_mode: none" in compose,
        "compose_read_only": "read_only: true" in compose,
        "compose_capabilities_dropped": "cap_drop:" in compose and "- ALL" in compose,
        "compose_no_new_privileges": "no-new-privileges:true" in compose,
        "compose_mounts_only_app": "./app:/app:ro" in compose and compose.count(":/") == 1,
        "dockerignore_excludes_grading": all(
            name in dockerignore
            for name in ("tests/", "solution/", "eval_logs/", "checkpoints/", "milestones/")),
    }
    report = {
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "all_passed": all(checks.values()),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "container_static_check.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = ["container static check"]
    for name in sorted(checks):
        lines.append("%s: %s" % (name, str(checks[name]).lower()))
    lines.append("passed %d of %d container checks" % (report["passed"], report["total"]))
    (OUT / "container_static_check.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    print("container static check: %d of %d checks passed" % (
        report["passed"], report["total"]))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
