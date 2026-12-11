"""Build paired, private MedAgentBench chart slices for AU Core assessment."""

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from .mab2 import PIN
from .mab2_au_export import export_patient
from .mab2_au_mapping import adapt
from .mab2_au_tasks import OBS_CODES, load_tasks, reference_value
from .snapshot import read_publication

SUITES = ("original", "new")
ROOT = Path(__file__).resolve().parents[1]


def encode(value):
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = encode(value)
    with path.open("xb") as stream:
        stream.write(raw)
    return sha(raw)


def inventory(checkout):
    return [(suite, task) for suite in SUITES for task in load_tasks(checkout, suite)]


def plan(tasks, per_family):
    counts = Counter()
    for suite, task in tasks:
        family = task["id"].split("_")[0]
        key = suite, family
        selected = task["mode"] == "read_only" and counts[key] < per_family
        counts[key] += 1
        yield (
            suite,
            task,
            {
                "suite": suite,
                "id": task["id"],
                "family": family,
                "mode": task["mode"],
                "status": "selected"
                if selected
                else "outside_sample"
                if task["mode"] == "read_only"
                else "excluded",
            },
        )


def records(bundle):
    return [entry["resource"] for entry in bundle["entry"]]


def publish(folder, identity, bundle, arm):
    directory = folder / arm / identity
    pin = write(directory / "bundle.json", bundle)
    manifest = {
        "bundle_sha256": pin,
        "converter": "mab2-au-v1/" + arm,
        "chart_only": True,
        "patient_reference": "Patient/" + records(bundle)[0]["id"],
        "coverage_policy": "Benchmark slice containing Patient and Observation only. No as-of filtering.",
    }
    metadata = write(directory / "manifest.json", manifest)
    return {
        "id": identity,
        "label": identity,
        "bundle": identity + "/bundle.json",
        "bundle_sha256": pin,
        "manifest_sha256": metadata,
    }


def compare(suite, task, original, mapped, *, audit=None):
    try:
        before = reference_value(suite, task, records(original))
        after = reference_value(suite, task, records(mapped))
    except ValueError as exc:
        if audit is not None:
            audit["reason"] = str(exc)
        return "reference_unresolved"
    if audit is not None:
        audit["private_reference"] = {"original": before, "adapted": after}
    if before != after:
        return "reference_changed"
    if -1 in before:
        return "matched_sentinel"
    return "matched_value"


def changed_target(suite, task, bundle, ledger):
    """Flag changed resources carrying the target code, even outside the grader window."""
    code = OBS_CODES.get((suite, task["id"].split("_")[0]))
    rows = records(bundle)
    return bool(code) and any(
        coding.get("code") == code
        for index in {change["index"] for change in ledger}
        for coding in rows[index].get("code", {}).get("coding", [])
    )


def frozen_source(folder):
    """Use only verified original captures. Missing patients never fall back to live FHIR."""
    raw = (folder / "summary.json").read_bytes()
    parent = json.loads(raw)
    root = (folder / "original").resolve()
    catalog = (root / "cohort.json").read_bytes()
    if parent["commit"] != PIN or sha(catalog) != parent["cohort_sha256"]["original"]:
        raise ValueError("Different release or source cohort")
    index = {}
    for entry in json.loads(catalog)["cases"]:
        path = (root / entry["bundle"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Unexpected source path")
        bundle, _, _, restricted = read_publication(path, entry=entry)
        patient = records(bundle)[0]
        if (
            not restricted
            or patient["resourceType"] != "Patient"
            or patient["id"] in index
        ):
            raise ValueError("Expected distinct patient-bound source slices")
        index[patient["id"]] = (path, entry)

    def get(mrn):
        if mrn not in index:
            raise RuntimeError("Patient absent from frozen source")
        path, entry = index[mrn]
        return read_publication(path, entry=entry)[0]

    return get, parent["source_image_as_supplied"], sha(raw), parent["per_family"]


def build(tasks, base, out, per_family, source_image, *, replay=None):
    """Sample in release order. Never substitute a later success for a failed extraction."""
    implementation = {
        p.name: sha(p.read_bytes())
        for p in [
            *sorted(Path(__file__).parent.glob("mab2_au*.py")),
            ROOT / "config/mab2-au-tasks.json",
        ]
    }
    parent_pin = None

    def capture(mrn):
        return export_patient(base, mrn, ["Observation"])

    default_limit = 1
    if replay is not None:
        capture, source_image, parent_pin, default_limit = frozen_source(replay)
    if per_family is None:
        per_family = default_limit
    if type(per_family) is not int or not 1 <= per_family <= 30:
        raise ValueError("Expected 1 to 30 questions per family")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    rows = list(plan(tasks, per_family))
    patients = {}
    cohorts = {"original": [], "adapted": []}
    changes = Counter()
    questions = []
    for suite, task, row in rows:
        if row["status"] != "selected":
            continue
        mrn = task["mrn"]
        if mrn not in patients:
            identity = f"chart-{len(patients) + 1:03d}"
            try:
                original = capture(mrn)
            except RuntimeError as exc:
                # Exporter errors are sanitised. Keep the diagnostic private.
                patients[mrn] = {"error": str(exc)}
            else:
                mapped, ledger = adapt(original)
                for arm, bundle in (("original", original), ("adapted", mapped)):
                    cohorts[arm].append(publish(out, identity, bundle, arm))
                ledger_pin = write(out / "private" / identity / "changes.json", ledger)
                changes.update(item["rule"] for item in ledger)
                patients[mrn] = {
                    "chart": identity,
                    "changed": bool(ledger),
                    "ledger_sha256": ledger_pin,
                }
        info = patients[mrn]
        if "error" in info:
            row.update(status="extraction_failed", error=info["error"])
            continue
        row.update(info)
        identity = info["chart"]
        pair = [
            json.loads((out / arm / identity / "bundle.json").read_bytes())
            for arm in cohorts
        ]
        row["status"] = compare(suite, task, *pair, audit=row)
        ledger = json.loads((out / "private" / identity / "changes.json").read_bytes())
        row["target_code_touched"] = changed_target(suite, task, pair[0], ledger)
        # Never pass the private task dictionary, grader fields or selection verdict to a candidate.
        questions.append(
            {
                "suite": suite,
                "id": task["id"],
                "chart": identity,
                "instruction": task["instruction"],
                "context": task["context"],
            }
        )
    pins = {
        arm: write(out / arm / "cohort.json", {"chart_only": True, "cases": cases})
        for arm, cases in cohorts.items()
        if cases
    }
    question_pin = write(out / "question-inventory.json", questions)
    ledger_pin = write(out / "private/tasks.json", [row for _, _, row in rows])
    totals = Counter(row["status"] for _, _, row in rows)
    table = [
        "# MedAgentBench transfer screen",
        "",
        (
            "Private development slices. Equal reconstructed values do not establish native grader "
            "agreement, Australian conformance or clinical equivalence. Sentinel values need review. "
            "The question inventory includes unresolved cases and is not an approved evaluation set."
        ),
        "",
        "| Suite | Family | Scope | Tasks | Outcomes |",
        "|---|---|---|---:|---|",
    ]
    groups = {}
    for _, task, row in rows:
        key = (row["suite"], row["family"], task["label"], row["mode"])
        groups.setdefault(key, Counter()).update([row["status"]])
    for (suite, family, label, mode), counts in groups.items():
        outcomes = ", ".join(f"{n} {k}" for k, n in sorted(counts.items()))
        table.append(
            f"| {suite} | {family} · {label} | {mode} | {sum(counts.values())} | {outcomes} |"
        )
    table.extend(
        [
            "",
            f"{len(questions)} extracted questions across {len(cohorts['original'])} charts.",
            f"Charts with coding changes: {sum(bool(p.get('changed')) for p in patients.values())}.",
            (
                f"Tasks with a change on a target-coded record (any date): "
                f"{sum(row.get('target_code_touched', False) for _, _, row in rows)}."
            ),
            "",
            (
                "Check private/tasks.json for exclusions and unresolved comparisons. "
                "Run the offline AU Core validator separately on both cohorts."
            ),
        ]
    )
    (out / "review.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    summary = {
        "version": 1,
        "commit": PIN,
        "source_image_as_supplied": source_image,
        "guide_target": "hl7.fhir.au.core#2.0.0",
        "per_family": per_family,
        "inventory": len(rows),
        "status": dict(totals),
        "charts": len(cohorts["original"]),
        "charts_changed": sum(bool(p.get("changed")) for p in patients.values()),
        "field_changes": dict(changes),
        "cohort_sha256": pins,
        "questions_sha256": question_pin,
        "private_tasks_sha256": ledger_pin,
        "implementation_sha256": implementation,
        "replayed_summary_sha256": parent_pin,
        "mapping_version": 2,
    }
    write(out / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument(
        "--out",
        type=Path,
        help="Fresh private output directory. Omit to inventory only.",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--replay",
        type=Path,
        help="Read verified original charts from a prior run, without HTTP.",
    )
    source.add_argument("--base", default="http://127.0.0.1:8080/fhir")
    parser.add_argument("--source-image", default="unverified")
    parser.add_argument(
        "--per-family",
        type=int,
        choices=range(1, 31),
        help="Default to one per family, or inherit the replay sample size.",
    )
    args = parser.parse_args()
    os.umask(0o077)
    tasks = inventory(args.checkout)
    print(dict(Counter(task["mode"] for _, task in tasks)))
    if args.out is None:
        return
    result = build(
        tasks,
        args.base,
        args.out,
        args.per_family,
        args.source_image,
        replay=args.replay,
    )
    print(result["status"], args.out / "review.md")
    if any(
        result["status"].get(k)
        for k in ("extraction_failed", "reference_changed", "reference_unresolved")
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
