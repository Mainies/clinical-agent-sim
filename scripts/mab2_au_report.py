"""Compare two completed offline AU Core screens of a MedAgentBench transfer."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from scripts.au_core_report import table
from scripts.validate_au_core import digest, prepare, summarise


def checked_run(root, transfer, arm):
    cohort = root / arm / "cohort.json"
    run = root / f"check-{arm}"
    audit = json.loads((run / "summary.json").read_bytes())
    outcomes = run / "outcomes.jsonl"
    if not (
        digest(cohort) == audit["cohort_sha256"] == transfer["cohort_sha256"][arm]
        and digest(outcomes) == audit["outcomes_sha256"]
        and audit["release"] == transfer["guide_target"]
    ):
        raise ValueError(f"{arm} validation inputs differ from the transfer or audit")

    # Replay the job list against the saved results. This also verifies each
    # publication and catches a missing or duplicated result, without running Java.
    with tempfile.TemporaryDirectory(dir=root) as folder:
        work = Path(folder)
        charts, skipped = prepare(cohort, work)
        (work / "outcomes.jsonl").symlink_to(outcomes.resolve())
        profiles, issues = summarise(work)
    if (
        sum(charts.values()) != transfer["charts"]
        or charts != audit["charts"]
        or profiles != audit["profiles"]
        or issues != audit["issue_counts"]
        or audit["unassessed"]
        != [
            {"source": s, "resource_type": t, "count": n}
            for (s, t), n in sorted(skipped.items())
        ]
    ):
        raise ValueError(f"{arm} validation counts differ from saved results")
    return audit


def comparison(root):
    transfer = json.loads((root / "summary.json").read_bytes())
    ledger = root / "private/tasks.json"
    if digest(ledger) != transfer["private_tasks_sha256"]:
        raise ValueError("Transfer task ledger differs from the completed export")
    tasks = json.loads(ledger.read_bytes())
    counts = Counter(task["status"] for task in tasks)
    if len(tasks) != transfer["inventory"] or counts != transfer["status"]:
        raise ValueError("Transfer counts differ from the task ledger")
    checks = {arm: checked_run(root, transfer, arm) for arm in ("original", "adapted")}
    for key in (
        "loaded_packages",
        "base",
        "validator_sha256",
        "java_source_sha256",
        "driver_sha256",
    ):
        if checks["original"][key] != checks["adapted"][key]:
            raise ValueError(f"Validation runs differ in {key}")

    totals, details = [], []
    for arm, audit in checks.items():
        profiles = audit["profiles"]
        checked = sum(p["checked"] for p in profiles)
        skipped = sum(p["count"] for p in audit["unassessed"])
        errors = sum(p["with_errors"] for p in profiles)
        warnings = sum(p["with_warnings"] for p in profiles)
        totals.append(
            [arm, f"{checked} / {checked + skipped}", skipped, errors, warnings]
        )
        details.extend(
            [p["profile"], arm, p["checked"], p["with_errors"], p["with_warnings"]]
            for p in profiles
        )
    lines = [
        "# MedAgentBench transfer and AU Core screening",
        "",
        (
            f"{transfer['inventory']} tasks in the inventory. The paired export contains "
            f"{transfer['charts']} distinct charts, of which {transfer['charts_changed']} changed."
        ),
        "",
        (
            "Transfer compares reconstructed reference values. A matching sentinel can mean missing evidence. "
            "These counts do not measure model accuracy or agreement with the official grader."
        ),
        "",
        *table(["Transfer outcome", "Tasks"], sorted(transfer["status"].items())),
        f"## {transfer['guide_target']}",
        "",
        (
            "Counts are resources. A resource may have errors and warnings. Compare coverage before "
            "interpreting error counts because mapping can change which profiles apply. "
            "Unassessed resources have no verdict. Offline checks alone cannot establish conformance."
        ),
        "",
        *table(
            [
                "Chart version",
                "Checked / total",
                "Unassessed",
                "With errors",
                "With warnings",
            ],
            totals,
        ),
        *table(
            ["Profile", "Chart version", "Checked", "With errors", "With warnings"],
            sorted(details),
        ),
        (
            "See [transfer review](review.md) for task families. The private check-original and "
            "check-adapted directories contain individual validator findings."
        ),
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    root = parser.parse_args().root
    destination = root / "comparison.md"
    destination.write_text(comparison(root), encoding="utf-8")
    print(destination)


if __name__ == "__main__":
    main()
