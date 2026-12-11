"""Private, deterministic retrieval checks for paired benchmark publications."""

import argparse
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

from .mab2_au import sha, write
from .mab2_au_tasks import AGE, OBS_CODES, reference_value
from .mab2_chart import frozen_access
from .rendering import ObservationRenderer, resource_text
from .snapshot import read_publication


def verified(path, expected):
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError("Transfer input hash mismatch")
    return json.loads(raw)


def search(access, kind, params):
    """Exhaust one exact-code search and verify each rendered source."""
    op, args = "fhir_search", {"resource_type": kind, "params": params}
    renderer = ObservationRenderer("clinical_list")
    records = {}
    pages = []
    while True:
        result = access.execute(op, args)
        rendered = renderer.render(op, result)
        body = result["fhir"]
        pages.append(sha(rendered.encode()))
        for entry in body.get("entry", []):
            record = entry["resource"]
            ref = kind + "/" + record["id"]
            if ref in records or resource_text(record) not in rendered:
                raise ValueError("Duplicate or incompletely rendered evidence")
            records[ref] = record
        links = [
            link["url"] for link in body.get("link", []) if link["relation"] == "next"
        ]
        if not links:
            break
        if (
            len(links) != 1
            or links[0] not in rendered
            or len(pages) > len(access.expected)
        ):
            raise ValueError("Unusable rendered continuation")
        op, args = "fhir_next_page", {"url": links[0]}
    if len(records) != body["total"]:
        raise ValueError("Incomplete search")
    return records, pages


def probe(access, key, question, expected):
    mrn = access.patient_ref.split("/")[1]
    patient, pages = search(access, "Patient", {"_id": mrn})
    if set(patient) != {access.patient_ref}:
        raise ValueError("Wrong patient")
    found = {}
    if key != AGE:
        code = OBS_CODES[key]
        found, extra = search(
            access, "Observation", {"patient": access.patient_ref, "code": code}
        )
        pages.extend(extra)
        target = {
            ref: r
            for ref, r in access.expected.items()
            if r["resourceType"] == "Observation"
            and any(c.get("code") == code for c in r.get("code", {}).get("coding", []))
        }
        if found != target:
            raise ValueError("Search omitted or changed source evidence")
    answer = reference_value(
        key[0], dict(question, mrn=mrn), [*patient.values(), *found.values()]
    )
    if answer != expected:
        raise ValueError("Delivered records do not reproduce the transfer reference")
    return {
        "observations": len(found),
        "pages": len(pages),
        "page_sha256": pages,
        "status": "missing_marker" if -1 in answer else "populated",
    }


def check(run, out):
    summary = json.loads((run / "summary.json").read_bytes())
    tasks = verified(run / "private/tasks.json", summary["private_tasks_sha256"])
    questions = {
        (q["suite"], q["id"]): q
        for q in verified(run / "question-inventory.json", summary["questions_sha256"])
    }
    grouped = defaultdict(list)
    skipped = Counter()
    for row in tasks:
        if row["status"] in {"matched_value", "matched_sentinel"}:
            grouped[row["chart"]].append(row)
        else:
            skipped[row["status"]] += 1
    if not grouped:
        raise ValueError("No matched transfer tasks")
    details = []
    lines = [
        "# Paired retrieval",
        "",
        "A scripted reader knows the search code and exhausts every page. Each rendered source was checked against the publication. The reference calculation used those returned records. No model, clinical judgement or live FHIR server was involved.",
        "",
        f"Outside this check by transfer status: {dict(skipped)}.",
        "",
        "| Arm | Populated | Missing marker | More than 8 calls | Maximum calls |",
        "|---|---:|---:|---:|---:|",
    ]
    for arm in ("original", "adapted"):
        root = (run / arm).resolve()
        cohort = verified(root / "cohort.json", summary["cohort_sha256"][arm])
        entries = {e["id"]: e for e in cohort["cases"]}
        if len(entries) != len(cohort["cases"]):
            raise ValueError("Duplicate chart")
        results = []
        for chart, rows in grouped.items():
            entry = entries[chart]
            path = (root / entry["bundle"]).resolve()
            if not path.is_relative_to(root):
                raise ValueError("Unexpected chart path")
            bundle, _, manifest, restricted = read_publication(path, entry=entry)
            if not restricted:
                raise ValueError("Expected restricted publication")
            access = frozen_access(bundle, snapshot_info=manifest)
            for row in rows:
                question = questions[row["suite"], row["id"]]
                if question["chart"] != chart:
                    raise ValueError("Question bound to another chart")
                result = probe(
                    access,
                    (row["suite"], row["family"]),
                    question,
                    row["private_reference"][arm],
                )
                results.append(
                    dict(result, arm=arm, chart=chart, suite=row["suite"], id=row["id"])
                )
            del access
        counts = Counter(r["status"] for r in results)
        calls = [r["pages"] for r in results]
        lines.append(
            f"| {arm} | {counts['populated']} | {counts['missing_marker']} | {sum(n > 8 for n in calls)} | {max(calls)} |"
        )
        details.extend(results)
    lines.extend(
        [
            "",
            "Calls include one patient lookup and all matching observation pages. Eight is a comparison point. Targeted date filters or initial demographics can reduce calls. Empty windows are checked separately. No action or context limit was enforced.",
            "",
            "| Arm | Chart | Suite | Question | Observation matches | Calls | Result |",
            "|---|---|---|---|---:|---:|---|",
        ]
    )
    for r in details:
        lines.append(
            "| {arm} | {chart} | {suite} | {id} | {observations} | {pages} | {status} |".format(
                **r
            )
        )
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    write(
        out / "checks.json",
        {
            "transfer_sha256": sha((run / "summary.json").read_bytes()),
            "checks": details,
        },
    )
    (out / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out / "review.md"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    print(check(args.run, args.out))


if __name__ == "__main__":
    main()
