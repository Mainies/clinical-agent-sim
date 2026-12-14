"""Check a Git checkout and its active EHR or mab2-au Python environment offline."""

import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
MODULES = ":(glob)clinical_sim/**/*.py"
# Include the whole Python package, as the paired runner pins its implementation.
# Restrict discovery to runtime paths. Never inventory the surrounding data tree.
SCOPE = (
    "requirements.lock.txt",
    MODULES,
    ":(glob)clinical_sim/static/*.js",
    ":(glob)clinical_sim/static/*.html",
    ":(glob)clinical_sim/static/*.css",
    ":(glob)config/**/*.json",
    "scripts/gb10.sh",
    "scripts/gb10_fhir.py",
    "scripts/gb10_mab2_au.py",
    "scripts/gb10_server.py",
    ":(glob)scripts/mab2*.py",
    "scripts/run_fhir_server.sh",
    "scripts/serve_medgemma.sh",
    "scripts/fetch_hapi_server.py",
    "scripts/au_core_report.py",
    "scripts/validate_au_core.py",
    "scripts/ValidateAuCore.java",
    "scripts/fetch_validator.py",
    "scripts/fetch_au_core.py",
    "scripts/check_release.py",
)


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root).decode("utf-8")


def packages(lock):
    installed = {}
    differences = {}
    for line in lock.splitlines():
        pin = line.partition("#")[0].strip()
        if not pin:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)", pin)
        if not match:
            raise ValueError("Expected exact package pins in requirements.lock.txt")
        name, expected = match.groups()
        try:
            installed[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed[name] = None
        if installed[name] != expected:
            differences[name] = {"expected": expected, "installed": installed[name]}
    if not installed:
        raise ValueError("Empty requirements.lock.txt")
    return installed, differences


def inspect_checkout(root):
    root = root.resolve()
    head = git(root, "rev-parse", "--verify", "HEAD").strip()
    # The paired runner fingerprints even ignored modules. Never inspect their
    # contents or print local filenames while reporting an incomplete inventory.
    if git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", MODULES):
        raise ValueError("Ignored Python modules in clinical_sim prevent release verification")
    status = git(root, "status", "--porcelain=v1", "-z", "--no-renames",
                 "--untracked-files=all", "--", *SCOPE)
    changes = {item[3:]: item[:2] for item in status.split("\0") if item}
    names = git(root, "ls-files", "-z", "--cached", "--others",
                "--exclude-standard", "--", *SCOPE)
    files = {}
    for name in sorted(set(names.split("\0")) - {""}):
        path = root / name
        if path.resolve() != path:
            raise ValueError(f"Unexpected symlink in release scope: {name}")
        if not path.exists() and name in changes:
            continue  # An unstaged deletion remains in the index.
        raw = path.read_bytes()
        files[name] = hashlib.sha256(raw).hexdigest()
        if name == "requirements.lock.txt":
            installed, differences = packages(raw.decode("utf-8"))
    if "requirements.lock.txt" not in files:
        raise ValueError("Missing requirements.lock.txt")
    encoded = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {
        "version": 1,
        "commit": head,
        "source_sha256": hashlib.sha256(encoded).hexdigest(),
        "files": files,
        "changes": changes,
        "python": platform.python_version(),
        "installed": installed,
        "package_differences": differences,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print the complete manifest")
    parser.add_argument("--expect", help="Require a source SHA-256 from another checkout")
    args = parser.parse_args(argv)
    if args.expect is not None and not re.fullmatch("[0-9a-f]{64}", args.expect):
        parser.error("--expect requires a lowercase SHA-256 digest")
    try:
        report = inspect_checkout(ROOT)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Release check failed: {error}", file=sys.stderr)
        return 2
    match = args.expect is None or report["source_sha256"] == args.expect
    report["ok"] = match and not (report["changes"] or report["package_differences"])
    if args.expect:
        report["expected_source_sha256"] = args.expect
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print("Commit", report["commit"])
        print("Source SHA-256", report["source_sha256"])
        print(f"Python {report['python']} · {len(report['installed'])} locked packages")
        for name, status in sorted(report["changes"].items()):
            print(status, name)
        for name, diff in report["package_differences"].items():
            print(f"{name} expected {diff['expected']}, found {diff['installed'] or 'missing'}")
        if not match:
            print("Source differs from the requested release")
        print("Release check passed" if report["ok"] else "Release drift detected")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
