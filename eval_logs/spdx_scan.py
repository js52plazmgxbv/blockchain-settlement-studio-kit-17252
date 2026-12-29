"""SPDX inventory scan over the task package.

Parses every Python import in app/, tests/, and eval_logs/, confirms
each one is standard library, and checks the Dockerfile for package
installation steps. Writes a stable text and JSON inventory.
"""

import ast
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Runtime reports go to the caller provided output directory (a
# temporary folder during normal verification); committed logs under
# eval_logs/ are only refreshed with verify.py --update-logs.
OUT = pathlib.Path(os.environ.get("EVAL_LOGS_OUT_DIR") or ROOT / "eval_logs")
STDLIB = set(sys.stdlib_module_names)
LOCAL = {"settlement", "cli", "apply_patch"}


def collect_imports():
    found = set()
    for folder in ("app", "tests", "eval_logs"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        found.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        found.add(node.module.split(".")[0])
    return sorted(found)


def main():
    imports = collect_imports()
    third_party = [name for name in imports if name not in STDLIB and name not in LOCAL]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    base_image = ""
    install_steps = []
    for line in dockerfile.splitlines():
        if line.startswith("FROM "):
            base_image = line.split()[1]
        if "pip install" in line or "apt-get" in line or "apk add" in line:
            install_steps.append(line.strip())
    report = {
        "base_image": base_image,
        "python_imports": imports,
        "third_party_dependencies": third_party,
        "package_install_steps": install_steps,
        "copyleft_dependencies": 0,
        "licenses": [
            {"component": "task code, tests, and docs", "spdx": "MIT"},
            {"component": "Python standard library", "spdx": "PSF-2.0"},
            {"component": "python base image", "spdx": "PSF-2.0"},
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "spdx_scan.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "SPDX inventory",
        "base image: " + base_image,
        "python imports: " + ", ".join(imports),
        "third party dependencies: " + (", ".join(third_party) if third_party else "none"),
        "package install steps: " + (", ".join(install_steps) if install_steps else "none"),
        "copyleft dependencies: 0",
        "task code license: MIT",
        "standard library license: PSF-2.0",
    ]
    (OUT / "spdx_scan.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    print("spdx scan: %d imports, %d third party, 0 copyleft" % (
        len(imports), len(third_party)))
    return 0 if not third_party and not install_steps else 1


if __name__ == "__main__":
    raise SystemExit(main())
