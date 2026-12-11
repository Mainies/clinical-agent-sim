"""Exercise the package lock without network access or an installed FHIR server."""

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import fetch_au_core as packages


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.lock = self.directory / "lock.json"
        override = patch.object(packages, "LOCK", self.lock)
        override.start()
        self.addCleanup(override.stop)
        self.entries = [
            self.package("hl7.fhir.au.core", "2.0.0", {"shared": "2", "bridge": "1"}),
            self.package("bridge", "1", {"shared": "1"}),
            self.package("shared", "1", {}),
            self.package("shared", "2", {}),
        ]
        self.save()

    def save(self):
        self.lock.write_text(json.dumps({"packages": self.entries}), encoding="utf-8")

    def package(self, name, version, dependencies):
        identity = {"name": name, "version": version, "dependencies": dependencies}
        content = json.dumps(identity).encode()
        path = self.directory / f"{name}#{version}.tgz"
        with tarfile.open(path, "w:gz") as archive:
            info = tarfile.TarInfo("package/package.json")
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        return dict(
            identity,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            url="https://example.invalid/package.tgz",
        )

    def test_transitive_pin_verified_but_excluded_from_direct_selection(self):
        self.assertEqual(
            [path.stem for path in packages.direct_packages(self.directory)],
            [packages.GUIDE, "shared#2", "bridge#1"],
        )
        (self.directory / "shared#1.tgz").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            packages.direct_packages(self.directory)

    def test_missing_pin_and_inconsistent_manifest(self):
        missing = self.entries.pop(2)
        self.save()
        with self.assertRaisesRegex(ValueError, "Missing dependency pin"):
            packages.verify_packages(self.directory)
        self.entries.append(missing)
        missing["dependencies"] = {"shared": "2"}
        self.save()
        with self.assertRaisesRegex(ValueError, "dependency mismatch"):
            packages.verify_packages(self.directory)

    def test_offline_never_fetches_and_failed_download_is_not_installed(self):
        target = self.directory / "shared#2.tgz"
        target.unlink()

        def bad_download(command, *, check):
            Path(command[command.index("--output") + 1]).write_bytes(b"incomplete")

        with patch.object(
            packages.subprocess, "run", side_effect=bad_download
        ) as fetch:
            with self.assertRaises(FileNotFoundError):
                packages.verify_packages(self.directory)
            fetch.assert_not_called()
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                packages.verify_packages(self.directory, download=True)
        self.assertFalse(target.exists())
