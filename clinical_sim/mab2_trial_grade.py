"""Private scoring for paired read-only MedAgentBench trials.

The local contract requires bare numeric JSON arrays. The optional CLI independently
submits the unedited answer to the released rule against the original FHIR server.
Neither verdict measures whether the evidence was retrieved.
"""

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

ARMS = ("original", "adapted")
RULES = {
    ("original", "task2"): "exact",
    ("original", "task4"): "exact",
    ("original", "task6"): "mean_glucose",
    ("original", "task7"): "exact",
    ("new", "task3"): "heart_rate",
}


def _numeric(values, size):
    return (
        isinstance(values, list)
        and len(values) == size
        and all(
            type(v) is int or (type(v) is float and math.isfinite(v)) for v in values
        )
    )


def _matches(rule, expected, actual):
    if rule == "exact":
        return expected == actual
    if rule == "heart_rate" and -1 in (expected, actual):
        return expected == actual
    # Preserve the two different published inequalities, even for the glucose
    # sentinel. Report literal missing-marker agreement separately.
    try:
        delta = abs(actual - expected)
    except OverflowError:
        return False
    return delta < 0.1 if rule == "mean_glucose" else delta <= 0.1


def grade(suite, task_id, reference, answer, *, failure=None):
    """Grade once after generation. An infrastructure failure has no score."""
    rule = RULES.get((suite, task_id.split("_")[0]))
    size = 2 if rule == "heart_rate" else 1
    if not rule or not _numeric(reference, size):
        raise ValueError("Unsupported task or invalid private target")
    absent = reference.count(-1)
    result = {
        "reference": reference,
        "missing": "none" if not absent else "all" if absent == size else "partial",
        "missing_markers_match": None,
    }
    if failure == "infra":
        return {**result, "status": "unscored", "passed": None}
    if failure:
        return {**result, "status": "incomplete", "passed": False}
    try:
        values = json.loads(answer) if isinstance(answer, str) else None
    except (ValueError, RecursionError):
        values = None
    if not _numeric(values, size):
        return {**result, "status": "format", "passed": False}
    pairs = list(zip(reference, values, strict=True))
    result["missing_markers_match"] = all((a == -1) == (b == -1) for a, b in pairs)
    passed = all(_matches(rule, a, b) for a, b in pairs)
    return {**result, "status": "pass" if passed else "incorrect", "passed": passed}


def _cell(value):
    """Quote arbitrary model text without activating Markdown links or HTML."""
    if value is None:
        return "—"
    text = str(value)
    if len(text) > 160:
        text = text[:160] + "…"
    if re.fullmatch(r"\[[0-9eE+., −-]*\]", text):
        return f"`{text}`"
    return re.sub(
        r"[^\w .,:+/−-]", lambda m: f"&#{ord(m[0])};", " ".join(text.splitlines())
    )


def _trace(path):
    if (
        not path
        or not re.fullmatch(r"[\w./-]+", path)
        or path.startswith("/")
        or ".." in Path(path).parts
    ):
        return "—"
    return f"[trace]({path})"


def _pairs(rows):
    pairs = {}
    for row in rows:
        key = row["suite"], row["id"]
        pair = pairs.setdefault(key, {})
        arm = row["arm"]
        if arm not in ARMS or arm in pair:
            raise ValueError("Unknown or duplicate trial arm")
        if pair:
            other = next(iter(pair.values()))
            if (row["chart"], row["grade"]["reference"]) != (
                other["chart"],
                other["grade"]["reference"],
            ):
                raise ValueError("Paired chart or target differs")
        pair[arm] = row
    return pairs


def report(rows):
    """One private review per trial, including partial and unscored pairs."""
    rows = list(rows)
    pairs = _pairs(rows)
    changes = Counter()
    for pair in pairs.values():
        scores = tuple(pair.get(arm, {}).get("grade", {}).get("passed") for arm in ARMS)
        changes[
            {
                (True, True): "both",
                (False, True): "gain",
                (True, False): "loss",
                (False, False): "neither",
            }.get(scores, "unpaired")
        ] += 1
    lines = [
        "# Private paired benchmark review",
        "",
        "| Paired outcome | Questions |",
        "|---|---:|",
        f"| Both passed | {changes['both']} |",
        f"| Only adapted passed | {changes['gain']} |",
        f"| Only original passed | {changes['loss']} |",
        f"| Neither passed | {changes['neither']} |",
        f"| At least one arm absent or unscored | {changes['unpaired']} |",
        f"| Total represented | {len(pairs)} |",
        "",
        (
            "Local scores require a numeric JSON array. Age and latest values must match exactly. "
            "Mean glucose uses absolute error below 0.1 and heart rate allows up to 0.1. "
            "A −1 marks an empty window. The glucose rule applies its tolerance even there. "
            "A marker mismatch flags any disagreement about which windows are empty."
        ),
        "",
        (
            "Malformed answers and incomplete agent runs count as unsuccessful. Infrastructure failures "
            "are unscored. These outcomes assess answers only. Inspect traces for delivered evidence."
        ),
        "",
        "| Arm | Empty target windows | Passed / scored | Incorrect | Format | Incomplete | Unscored | Marker mismatches |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in ARMS:
        for missing in ("none", "partial", "all", "combined"):
            grades = [
                r["grade"]
                for r in rows
                if r["arm"] == arm
                and (missing == "combined" or r["grade"]["missing"] == missing)
            ]
            counts = Counter(g["status"] for g in grades)
            mismatch = sum(g["missing_markers_match"] is False for g in grades)
            lines.append(
                f"| {arm} | {missing} | {counts['pass']} / {len(grades) - counts['unscored']} | "
                f"{counts['incorrect']} | {counts['format']} | {counts['incomplete']} | {counts['unscored']} | {mismatch} |"
            )
    lines.extend(
        [
            "",
            "Answers below are previews. The private results file retains the submitted text.",
            "",
            "| Question | Chart | Arm | Target | Answer | Outcome | Engine | Stop reason | Actions | Calls | Input tokens | Output tokens | Trace |",
            "|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for pair in pairs.values():
        for arm in ARMS:
            if arm not in pair:
                continue
            row = pair[arm]
            g = row["grade"]
            cells = [
                f"{row['suite']}/{row['id']}",
                row["chart"],
                arm,
                g["reference"],
                row.get("answer"),
                g["status"]
                + (" (marker mismatch)" if g["missing_markers_match"] is False else ""),
                *(
                    row.get(k)
                    for k in (
                        "status",
                        "stop_reason",
                        "actions",
                        "model_calls",
                        "input_tokens",
                        "output_tokens",
                    )
                ),
            ]
            lines.append(
                "| " + " | ".join([*map(_cell, cells), _trace(row.get("trace"))]) + " |"
            )
    return "\n".join(lines) + "\n"


def compare_native(checkout, run, trial, port, destination):
    """Regrade submitted answers only, without substituting reconstructed targets."""
    from scripts.mab2_au_grader import released_checker

    from .mab2 import PIN
    from .mab2_au import inventory, sha

    raw = (run / "summary.json").read_bytes()
    summary = json.loads(raw)
    trial_plan = json.loads((trial / "plan.json").read_bytes())
    ledger = (run / "private/tasks.json").read_bytes()
    if (
        summary["commit"] != PIN
        or sha(raw) != trial_plan["transfer_sha256"]
        or sha(ledger) != summary["private_tasks_sha256"]
    ):
        raise ValueError("Transfer and trial differ")
    targets = {
        (t["suite"], t["id"]): t
        for t in json.loads(ledger)
        if t["status"] in ("matched_value", "matched_sentinel")
    }
    tasks = {
        (suite, t["id"]): t
        for suite, t in inventory(checkout)
        if t["mode"] == "read_only"
    }
    rows = [
        json.loads(line) for line in (trial / "results.jsonl").read_bytes().splitlines()
    ]
    if not rows:
        raise ValueError("No trial results")
    _pairs(rows)
    planned = {(q["suite"], q["id"]): q["chart"] for q in trial_plan["questions"]}
    if len(planned) != len(trial_plan["questions"]):
        raise ValueError("Duplicate planned question")
    verify = released_checker(checkout, port)
    counts = Counter()
    missing = len(planned) * 2 - len(rows)
    if missing:
        counts["missing"] = missing
    lines = [
        "# Private comparison with released graders",
        "",
        (
            "Both arms use the unchanged source server and an empty write history. "
            "Each submitted answer goes to the released rule verbatim. This is an answer check. "
            "It cannot reproduce a published agent run or verify retrieval. "
            "The local rule requires a numeric JSON array. Released rules sometimes accept additional forms. "
            "Incomplete runs and infrastructure failures have no submitted answer to compare."
        ),
        "",
        f"{len(rows)} of {2 * len(planned)} planned arm results available.",
        "",
        "| Question | Chart | Arm | Local | Released | Agreement |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        key = row["suite"], row["id"]
        arm = row["arm"]
        target = targets[key]
        expected = target["private_reference"][arm]
        local = row["grade"]
        if (
            row["chart"] != planned[key]
            or row["chart"] != target["chart"]
            or local["reference"] != expected
        ):
            raise ValueError("Trial target differs from transfer")
        if local["status"] in ("unscored", "incomplete"):
            outcome, agreement = "Skipped", "skipped"
        else:
            answer = row["answer"]
            if not isinstance(answer, str) or grade(*key, expected, answer) != local:
                raise ValueError("Stored local verdict differs from replay")
            outcome = verify(key[0], tasks[key], answer)
            if outcome == "Unscored error":
                agreement = "error"
            elif local["passed"] == (outcome == "Accepted"):
                agreement = "agree"
            else:
                agreement = "disagree"
        counts[agreement] += 1
        cells = ["/".join(key), row["chart"], arm, local["status"], outcome, agreement]
        lines.append("| " + " | ".join(map(_cell, cells)) + " |")
    with open(
        destination,
        "x",
        encoding="utf-8",
        opener=lambda path, flags: os.open(path, flags, 0o600),
    ) as stream:
        stream.write("\n".join(lines) + "\n")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkout", "run", "trial", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    try:
        counts = compare_native(
            args.checkout, args.run, args.trial, args.port, args.report
        )
    except (
        ValueError,
        TypeError,
        LookupError,
        OSError,
        RuntimeError,
        ImportError,
    ) as exc:
        parser.exit(
            2,
            f"Comparison failed ({type(exc).__name__}). Check inputs and use a fresh report path.\n",
        )
    print(json.dumps(counts, sort_keys=True))
    return int(set(counts) != {"agree"})


if __name__ == "__main__":
    raise SystemExit(main())
