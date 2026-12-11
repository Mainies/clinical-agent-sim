"""Install or verify the pinned AU Core package graph without patient data."""

import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "config/au-core-packages.json"
PACKAGES = ROOT / ".runtime/au-core/packages"
GUIDE = "hl7.fhir.au.core#2.0.0"


def _dependencies(entry):
    return [f"{name}#{version}" for name, version in entry["dependencies"].items()]


def _locked():
    """Resolve breadth first so direct dependencies always precede older releases."""
    entries = {}
    for entry in json.loads(LOCK.read_text(encoding="utf-8"))["packages"]:
        key = f"{entry['name']}#{entry['version']}"
        if not re.fullmatch(r"[a-z0-9.-]+#[a-z0-9.-]+", key) or key in entries:
            raise ValueError(f"Invalid or duplicate package {key}")
        entries[key] = entry

    pending = [GUIDE]
    ordered = {}
    while pending:
        key = pending.pop(0)
        if key in ordered:
            continue
        if key not in entries:
            raise ValueError(f"Missing dependency pin for {key}")
        ordered[key] = entries.pop(key)
        pending.extend(_dependencies(ordered[key]))
    if entries:
        raise ValueError(f"Unreferenced pins: {sorted(entries)}")
    return ordered


def _verify(path, entry):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {path}")
    with (
        tarfile.open(path, "r:gz") as archive,
        archive.extractfile("package/package.json") as manifest,
    ):
        actual = json.load(manifest)
    if (
        actual.get("name") != entry["name"]
        or actual.get("version") != entry["version"]
        or actual.get("dependencies", {}) != entry["dependencies"]
    ):
        raise ValueError(f"Package identity or dependency mismatch for {path}")


def _install(path, entry):
    with tempfile.TemporaryDirectory(dir=path.parent) as staging:
        temp = Path(staging) / path.name
        subprocess.run(
            [
                "curl",
                "--proto",
                "=https",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--retry",
                "2",
                "--max-time",
                "180",
                "--output",
                str(temp),
                entry["url"],
            ],
            check=True,
        )
        _verify(temp, entry)
        temp.replace(path)


def verify_packages(directory: Path = PACKAGES, *, download=False) -> list[Path]:
    """Verify the complete dependency closure. Network access requires explicit opt-in."""
    entries = _locked()
    if download:
        directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for key, entry in entries.items():
        path = directory / f"{key}.tgz"
        if download and not path.exists():
            _install(path, entry)
        else:
            _verify(path, entry)
        paths.append(path)
    return paths


def direct_packages(directory: Path = PACKAGES) -> list[Path]:
    """Verify all pins, then select the guide and its direct R4 dependencies.

    SMART and IPA transitively reference R5 and older R4 artefacts. Loading those
    into the same validator risks resolving a canonical URL to the wrong version.
    """
    paths = verify_packages(directory)
    keys = {GUIDE, *_dependencies(_locked()[GUIDE])}
    return [path for path in paths if path.stem in keys]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=PACKAGES)
    parser.add_argument(
        "--offline", action="store_true", help="Only verify existing files"
    )
    args = parser.parse_args()
    try:
        paths = verify_packages(args.directory, download=not args.offline)
    except (
        OSError,
        ValueError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(1, f"AU Core package verification failed: {exc}\n")
    print(f"Verified {GUIDE} and {len(paths) - 1} dependencies in {args.directory}")


if __name__ == "__main__":
    main()
