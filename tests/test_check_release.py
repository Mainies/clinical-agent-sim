"""Offline release checks against an isolated synthetic Git checkout."""

from contextlib import redirect_stdout
from importlib import metadata
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import check_release


class ReleaseCheck(unittest.TestCase):
    def git(self, *args):
        subprocess.run(["git", *args], check=True, cwd=self.root, capture_output=True)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "--quiet")
        self.write("requirements.lock.txt", "example==1.0\n")
        self.write("clinical_sim/app.py", "original")
        self.write("clinical_sim/static/app.js", "original")
        self.write("config/compact.json", "{}")
        self.write("scripts/gb10_mab2_au.py", "original")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "--no-gpg-sign", "-m", "Synthetic release")
        self.enterContext(patch.object(check_release, "ROOT", self.root))
        self.version = self.enterContext(patch.object(metadata, "version", return_value="1.0"))

    def run_check(self, *args):
        output = StringIO()
        with redirect_stdout(output):
            code = check_release.main(["--json", *args])
        return code, json.loads(output.getvalue())

    def test_runtime_sources_and_worktree_drift(self):
        code, clean = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(len(clean["files"]), 5)
        self.write("scripts/build_charter.py", "exclude")
        self.write("runs/trial/result.json", "exclude")
        self.write(".env", "exclude")
        self.assertEqual(self.run_check(), (0, clean))
        self.assertEqual(self.run_check("--expect", clean["source_sha256"])[0], 0)
        self.assertEqual(self.run_check("--expect", "0" * 64)[0], 1)

        self.write("clinical_sim/app.py", "modified")
        self.write("clinical_sim/added.py", "untracked")
        self.write("config/compact.json", "changed")
        self.git("add", "config/compact.json")
        (self.root / "clinical_sim/static/app.js").unlink()
        code, dirty = self.run_check()
        self.assertEqual(code, 1)
        self.assertNotEqual(dirty["source_sha256"], clean["source_sha256"])
        self.assertNotIn("clinical_sim/static/app.js", dirty["files"])
        self.assertIn("clinical_sim/added.py", dirty["files"])
        self.assertEqual(dirty["changes"], {
            "clinical_sim/app.py": " M",
            "clinical_sim/added.py": "??",
            "config/compact.json": "M ",
            "clinical_sim/static/app.js": " D",
        })

    def test_dependency_drift_is_separate_from_source(self):
        _, clean = self.run_check()
        for installed in ("2.0", None):
            self.version.side_effect = None if installed else metadata.PackageNotFoundError
            self.version.return_value = installed
            code, report = self.run_check()
            self.assertEqual(code, 1)
            self.assertEqual(report["source_sha256"], clean["source_sha256"])
            self.assertEqual(report["package_differences"]["example"],
                             {"expected": "1.0", "installed": installed})

    def test_ignored_modules_prevent_source_verification(self):
        self.write(".gitignore", "*.private.py\n")
        self.write("clinical_sim/local.private.py", "excluded")
        with self.assertRaisesRegex(ValueError, "Ignored Python modules"):
            check_release.inspect_checkout(self.root)
