"""Convert an explicit NEJM directory into an immutable, separate FHIR cohort."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from .convert import VERSION, check_fidelity, convert, make_bundle, project_patient, write_json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def convert_collection(source, output, expected_count=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError("Choose a fresh versioned output directory")
    if source == output or source in output.parents:
        raise ValueError("Derived output must be outside the source directory")
    files = sorted(source.glob("*.json"))
    if not files or (expected_count is not None and len(files) != expected_count):
        raise ValueError("Input count differs from the expected nonempty collection")
    # Preflight every source before publishing any output. No clinical text in logs.
    hashes, identities = {}, set()
    for path in files:
        raw = json.loads(path.read_bytes())
        identity = raw.get("case_id")
        if not isinstance(identity, str) or not identity or identity in identities:
            raise ValueError("Missing or duplicate source case identity")
        identities.add(identity)
        patient = project_patient(raw)
        bundle, _, _ = make_bundle(patient)
        check_fidelity(bundle, patient)
        hashes[path.name] = digest(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".nejm-conversion-", dir=output.parent))
    try:
        cases, counts = [], Counter()
        for index, path in enumerate(files, 1):
            name = f"case-{index:03d}"
            result = convert(path, staging / name)
            manifest = json.loads((staging / name / "manifest.json").read_text())
            if manifest["source_sha256"] != hashes[path.name]:
                raise ValueError("Source changed after preflight")
            counts.update(result["resource_counts"])
            cases.append({"directory": name, "source_file": path.name,
                          "source_sha256": hashes[path.name],
                          "bundle_sha256": manifest["bundle_sha256"],
                          "patient_reference": result["patient_reference"],
                          "resource_counts": result["resource_counts"]})
        if sorted(source.glob("*.json")) != files or any(digest(p) != hashes[p.name] for p in files):
            raise ValueError("Source collection changed during conversion")
        manifest = {"schema_version": "nejm-fhir-collection/1.0", "converter": VERSION,
                    "fhir_version": "4.0.1", "source_directory": str(source),
                    "purpose": "development_evaluation", "case_count": len(cases),
                    "resource_counts": dict(counts), "cases": cases,
                    "source_bytes_preserved": True, "clinical_review": "pending",
                    "fhir_validation": "pending", "server_import": "not_imported",
                    "notes": ["Manifest and private directories are not candidate-accessible",
                              "Only bundle.json files are eligible for FHIR import",
                              "Membership preserved; no training allocation or new variants"]}
        write_json(staging / "manifest.json", manifest)
        write_json(staging / "cohort.json", {"cases":[{
            "id":c["directory"], "label":"NEJM " + c["directory"],
            "bundle":c["directory"] + "/bundle.json",
            "bundle_sha256":c["bundle_sha256"]} for c in cases]})
        # Never replace an existing cohort, including one created during this run.
        if output.exists():
            raise ValueError("Output appeared during conversion")
        staging.rename(output)
        return {"output": str(output), "case_count": len(cases), "resource_counts": dict(counts)}
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-count", type=int)
    args = parser.parse_args()
    print(json.dumps(convert_collection(args.source, args.output, args.expected_count), indent=2))


if __name__ == "__main__":
    main()
