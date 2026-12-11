"""Screen published R4 resources against selected AU Core 2.0.0 profiles offline.

Run as python -m scripts.validate_au_core. Findings describe individual instances.
They cannot certify reference closure, complete terminology or actor obligations.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

from clinical_sim.consolidate import sources
from clinical_sim.navigation import observation_categories
from clinical_sim.snapshot import read_publication

ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / "scripts/ValidateAuCore.java"
JAR = ROOT / ".runtime/hapi/9.0.0/hapi-fhir-cli.jar"
PACKAGE = "hl7.fhir.au.core#2.0.0.tgz"
BASE = "http://hl7.org.au/fhir/core/StructureDefinition/au-core-"
TYPES = {
    "Patient",
    "Encounter",
    "Condition",
    "AllergyIntolerance",
    "Medication",
    "MedicationRequest",
    "MedicationStatement",
    "Organization",
    "Location",
    "Practitioner",
    "PractitionerRole",
    "Procedure",
    "Immunization",
    "RelatedPerson",
    "HealthcareService",
}
VITALS = {
    "85354-9": "bloodpressure",
    "8302-2": "bodyheight",
    "8310-5": "bodytemp",
    "29463-7": "bodyweight",
    "8867-4": "heartrate",
    "9279-1": "resprate",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def target(resource):
    kind = resource["resourceType"]
    if kind in TYPES:
        return kind.lower()
    if kind != "Observation":
        return None
    candidates = {
        VITALS[item["code"]]
        for item in resource.get("code", {}).get("coding", [])
        if item.get("system") == "http://loinc.org" and item.get("code") in VITALS
    }
    if "laboratory" in observation_categories(resource):
        candidates.add("diagnosticresult-path")
    return next(iter(candidates)) if len(candidates) == 1 else None


def definitions(packages, destination):
    """Prefer the versions specified directly by AU Core. HAPI supplies base R4."""
    selected = [p for p in packages if not p.name.startswith("hl7.fhir.r4.core#")]
    if not selected or selected[0].name != PACKAGE:
        raise ValueError("Expected AU Core first in the verified dependency set")
    seen = set()
    with destination.open("w", encoding="utf8") as output:
        for path in selected:
            with tarfile.open(path) as archive:
                for item in archive:
                    if (
                        not item.isfile()
                        or not item.name.startswith(
                            (
                                "package/StructureDefinition-",
                                "package/CodeSystem-",
                                "package/ValueSet-",
                            )
                        )
                        or not item.name.endswith(".json")
                        or item.name.count("/") != 1
                    ):
                        continue
                    data = json.load(archive.extractfile(item))
                    key = data["resourceType"], data["url"]
                    if key not in seen:
                        output.write(json.dumps(data) + "\n")
                        seen.add(key)
    return {p.name: digest(p) for p in selected}


def prepare(cohort, work):
    charts, skipped = Counter(), Counter()
    seen = set()
    with (work / "jobs.jsonl").open("w") as jobs:
        for path, entry, _ in sources([cohort], []):
            bundle, pin, manifest, _ = read_publication(path, entry=entry)
            if pin in seen:
                raise ValueError("Duplicate bundle in cohort")
            seen.add(pin)
            source = (manifest or {}).get("converter", "unspecified")
            charts[source] += 1
            copy = work / (pin + ".json")
            copy.write_bytes(path.read_bytes())
            if digest(copy) != pin:
                raise ValueError("Bundle changed during audit")
            for index, item in enumerate(bundle["entry"]):
                resource = item["resource"]
                profile = target(resource)
                if profile is None:
                    skipped[source, resource["resourceType"]] += 1
                    continue
                job = {
                    "source": source,
                    "bundle_sha256": pin,
                    "index": index,
                    "reference": resource["resourceType"] + "/" + resource["id"],
                    "profile": BASE + profile,
                }
                jobs.write(json.dumps(job) + "\n")
    return charts, skipped


def summarise(work):
    profiles, issue_codes = {}, Counter()
    with (
        (work / "jobs.jsonl").open() as jobs,
        (work / "outcomes.jsonl").open() as results,
    ):
        for expected, result in zip(jobs, results, strict=True):
            row = json.loads(result)
            issues = row.pop("issues")
            errors = row.pop("errors")
            if row != json.loads(expected) or type(errors) is not bool:
                raise ValueError("Validator output differs from requested jobs")
            key = row["source"], row["profile"].removeprefix(BASE)
            counts = profiles.setdefault(key, Counter())
            counts["checked"] += 1
            counts["with_errors"] += int(errors)
            counts["with_warnings"] += int(
                any(i["severity"] == "WARNING" for i in issues)
            )
            for issue in issues:
                code = issue["code"] or "unclassified"
                # Only include the schema path in aggregates. Full diagnostics may contain patient data.
                field = ""
                if code.startswith("Validation_VAL_Profile_Minimum"):
                    match = re.match(
                        r"^([A-Z][A-Za-z]+(?:[.][A-Za-z]+(?:\[x\])?)+)",
                        issue["detail"] or "",
                    )
                    if match:
                        field = match[1]
                issue_codes[(*key, issue["severity"], code, field)] += 1
    if not profiles:
        raise ValueError("No eligible resources")
    return (
        [dict(source=s, profile=p, **v) for (s, p), v in sorted(profiles.items())],
        [
            {
                "source": s,
                "profile": p,
                "severity": l,
                "code": c,
                "field": f,
                "count": n,
            }
            for (s, p, l, c, f), n in sorted(issue_codes.items())
        ],
    )


def main():
    from scripts.fetch_au_core import direct_packages

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--packages", type=Path, default=ROOT / ".runtime/au-core/packages"
    )
    args = parser.parse_args()
    packages = direct_packages(args.packages)
    os.umask(0o077)
    args.out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=args.out) as temp:
        work = Path(temp)
        loaded = definitions(packages, work / "definitions.jsonl")
        charts, skipped = prepare(args.cohort, work)
        with (args.out / "validator.log").open("w") as log:
            subprocess.run(
                ["java", "-Xmx3g", "-cp", str(JAR), str(JAVA), str(work)],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        profiles, issues = summarise(work)
        summary = {
            "scope": "Offline single-resource screening. References, external terminology and actor obligations require separate review.",
            "release": "hl7.fhir.au.core#2.0.0",
            "loaded_packages": loaded,
            "base": "HAPI bundled R4",
            "validator_sha256": digest(JAR),
            "java_source_sha256": digest(JAVA),
            "driver_sha256": digest(Path(__file__)),
            "cohort_sha256": digest(args.cohort),
            "charts": charts,
            "profiles": profiles,
            "unassessed": [
                {"source": s, "resource_type": t, "count": n}
                for (s, t), n in sorted(skipped.items())
            ],
            "issue_counts": issues,
            "outcomes_sha256": digest(work / "outcomes.jsonl"),
        }
        (work / "outcomes.jsonl").rename(args.out / "outcomes.jsonl")
        (work / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (work / "summary.json").rename(args.out / "summary.json")
    print(
        f"Screened {sum(p['checked'] for p in profiles)} resources across {sum(charts.values())} charts."
    )
    print(
        f"Resources with errors: {sum(p['with_errors'] for p in profiles)}. Unassessed: {sum(skipped.values())}."
    )
    print(
        f"Review private findings in {args.out}. Completion records execution, not conformance."
    )


if __name__ == "__main__":
    main()
