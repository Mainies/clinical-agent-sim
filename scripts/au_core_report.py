"""Render a local AU Core review using aggregate counts and verified published inputs."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from clinical_sim.consolidate import sources
from clinical_sim.snapshot import read_publication
from scripts.validate_au_core import BASE, digest, target


def terminology(cohort, outcomes):
    """Count coding presence on assessed observations. Verify every bundle against the run."""
    expected = set()
    with outcomes.open() as stream:
        for line in stream:
            row = json.loads(line)
            expected.add((row["bundle_sha256"], row["index"], row["profile"]))
    counts = defaultdict(Counter)
    for path, entry, _ in sources([cohort], []):
        bundle, pin, manifest, _ = read_publication(path, entry=entry)
        source = (manifest or {}).get("converter", "unspecified")
        for index, item in enumerate(bundle["entry"]):
            resource = item["resource"]
            profile = target(resource)
            if profile is None:
                continue
            key = pin, index, BASE + profile
            if key not in expected:
                raise ValueError("Cohort or profile selection differs from this audit")
            expected.remove(key)
            if resource["resourceType"] != "Observation":
                continue
            tally = counts[source, profile]
            systems = {
                c.get("system")
                for c in resource.get("code", {}).get("coding", [])
                if c.get("code") and c.get("system")
            }
            tally["total"] += 1
            tally["uncoded"] += int(not systems)
            tally["loinc"] += int("http://loinc.org" in systems)
            tally["snomed"] += int("http://snomed.info/sct" in systems)
            if "valueQuantity" in resource:
                quantity = resource["valueQuantity"]
                tally["quantity"] += 1
                if quantity.get(
                    "system"
                ) == "http://unitsofmeasure.org" and quantity.get("code"):
                    tally["ucum"] += 1
    if expected:
        raise ValueError("Some assessed resources are missing from this cohort")
    return counts


def table(headers, rows):
    def line(cells):
        return (
            "| "
            + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells)
            + " |"
        )

    return [
        line(headers),
        line(["---"] * len(headers)),
        *(line(row) for row in rows),
        "",
    ]


def report(summary, coding):
    profiles = summary["profiles"]
    skipped = summary["unassessed"]
    checked = sum(p["checked"] for p in profiles)
    errors = sum(p["with_errors"] for p in profiles)
    other = sum(p["count"] for p in skipped)
    lines = [
        f"# {summary['release']} resource review",
        "",
        summary["scope"],
        "",
        (
            f"{sum(summary['charts'].values()):,} charts contain {checked + other:,} resources. "
            f"The validator checked {checked:,} against a selected profile and reported errors on {errors:,}. "
            f"Profile selection left {other:,} resources unassessed."
        ),
        "",
        "Warnings can overlap errors. Review terminology and references even for resources with zero errors.",
        "",
        "## Profile results",
        "",
    ]
    lines += table(
        ["Source", "Profile", "Checked", "With errors", "With warnings"],
        (
            [
                p[k]
                for k in (
                    "source",
                    "profile",
                    "checked",
                    "with_errors",
                    "with_warnings",
                )
            ]
            for p in profiles
        ),
    )
    lines += [
        "## Observation coding",
        "",
        (
            "Counts describe coding presence on assessed observations. LOINC and SNOMED CT can overlap. "
            "UCUM counts cover top-level valueQuantity only. Code validity and clinical equivalence require review."
        ),
        "",
    ]
    lines += table(
        [
            "Source",
            "Profile",
            "Total",
            "No system and code pair",
            "LOINC",
            "SNOMED CT",
            "UCUM / quantities",
        ],
        (
            [
                s,
                p,
                c["total"],
                c["uncoded"],
                c["loinc"],
                c["snomed"],
                f"{c['ucum']} / {c['quantity']}",
            ]
            for (s, p), c in sorted(coding.items())
        ),
    )
    lines += ["## Unassessed resources", ""]
    lines += table(
        ["Source", "Type", "Count"],
        ([p["source"], p["resource_type"], p["count"]] for p in skipped),
    )
    lines += [
        "## Validator findings",
        "",
        "Counts below are messages. One resource can produce several. The field appears when a minimum-cardinality message identifies it. Inspect individual findings in the private outcomes file.",
        "",
    ]
    lines += table(
        ["Source", "Profile", "Severity", "Rule", "Field", "Count"],
        (
            [p[k] for k in ("source", "profile", "severity", "code", "field", "count")]
            for p in sorted(
                summary["issue_counts"], key=lambda i: (i["severity"], -i["count"])
            )
        ),
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads((args.run / "summary.json").read_bytes())
    outcomes = args.run / "outcomes.jsonl"
    if (
        digest(args.cohort) != summary["cohort_sha256"]
        or digest(outcomes) != summary["outcomes_sha256"]
    ):
        raise ValueError("Input digest differs from the completed audit")
    content = report(summary, terminology(args.cohort, outcomes))
    destination = args.run / "review.md"
    destination.write_text(content, encoding="utf-8")
    print(destination)


if __name__ == "__main__":
    main()
