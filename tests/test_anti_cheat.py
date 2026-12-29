"""Anti cheat and isolation checks over the task package itself."""

import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class AntiCheatTests(unittest.TestCase):
    def test_solution_patch_has_no_seed_answers(self):
        seed = json.loads(read("app/seed.json"))
        patch = read("solution/reference.patch")
        for batch in seed["batches"]:
            self.assertNotIn(batch["batch_id"], patch)
            self.assertNotIn(batch["idempotency_key"], patch)
        self.assertNotIn(seed["signing_material"], patch)

    def test_alt_patch_has_no_seed_answers(self):
        seed = json.loads(read("app/seed.json"))
        patch = read("solution/alt_impl.patch")
        for batch in seed["batches"]:
            self.assertNotIn(batch["batch_id"], patch)

    def test_dockerfile_copies_only_app(self):
        dockerfile = read("Dockerfile")
        copy_lines = [ln for ln in dockerfile.splitlines() if ln.startswith("COPY")]
        self.assertEqual(copy_lines, ["COPY app/ /app/"])
        for forbidden in ("tests", "solution", "checkpoints", "eval_logs"):
            self.assertNotIn(forbidden, dockerfile)

    def test_compose_mounts_only_app_and_no_network(self):
        compose = read("docker-compose.yml")
        self.assertIn("./app:/app:ro", compose)
        self.assertIn("network_mode: none", compose)
        for forbidden in ("tests", "solution", "checkpoints", "eval_logs"):
            self.assertNotIn(forbidden, compose)

    def test_app_has_no_network_or_process_calls(self):
        for path in sorted((ROOT / "app").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for token in ("socket", "urllib", "requests", "subprocess", "os.system"):
                self.assertNotIn(token, text, path.name)

    def test_no_credential_shaped_strings_in_app(self):
        pattern = re.compile(r"(ghp_|github_pat_|sk-live|BEGIN [A-Z ]*PRIVATE KEY)")
        for path in sorted((ROOT / "app").rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                self.assertIsNone(pattern.search(path.read_text(encoding="utf-8")), str(path))

    def test_no_third_party_dependency_files(self):
        for name in ("requirements.txt", "Pipfile", "pyproject.toml", "setup.py"):
            self.assertFalse((ROOT / name).exists(), name)
        dockerfile = read("Dockerfile")
        self.assertNotIn("pip install", dockerfile)
        self.assertNotIn("apt-get", dockerfile)


if __name__ == "__main__":
    unittest.main()
