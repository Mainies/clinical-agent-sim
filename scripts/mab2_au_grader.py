"""Check private conversion targets against the released graders on a local source server."""

import argparse
import contextlib
import importlib
import io
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clinical_sim.mab2 import PIN
from clinical_sim.mab2_au import inventory, plan, sha
from clinical_sim.mab2_au_export import _get
from clinical_sim.mab2_au_tasks import _context_time


def released_checker(checkout, port):
    """Use after inventory() has verified the release. Only read-only families may run."""
    if not 1 <= port <= 65535 or port == 8088:
        raise ValueError("Expected isolated benchmark port")
    src = checkout.resolve() / "medagentbench_v2/src"
    sys.path.insert(0, str(src))
    base = f"http://127.0.0.1:{port}/fhir/"

    def read(url):
        if not url.startswith((base + "Patient?", base + "Observation?")):
            raise ValueError("Unexpected grader endpoint")
        bundle = _get(port, "/fhir/" + url.removeprefix(base), 60)
        if bundle.get("resourceType") != "Bundle" or bundle.get("type") != "searchset":
            raise ValueError("Expected a search result")
        return {"data": json.dumps(bundle)}

    def verify(suite, task, result):
        family = task["id"].split("_")[0]
        allowed = {"original": {"task2", "task4", "task6", "task7"}, "new": {"task3"}}
        if family not in allowed.get(suite, ()):
            raise ValueError("Unsupported grader")
        module = "refsol" if suite == "original" else "new_refsol"
        rules = importlib.import_module("medagentbenchevals." + module)
        if not Path(rules.__file__).resolve().is_relative_to(src):
            raise ValueError("Unexpected upstream import")
        grade = getattr(rules, family)
        case = dict(task, eval_MRN=task["mrn"])
        # Native rules print reference values. Never copy these to candidate output.
        with (
            patch.object(rules, "send_get_request", read),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                ok = grade(case, SimpleNamespace(history=[], result=result), base)
            except (
                RuntimeError,
                ValueError,
                LookupError,
                TypeError,
                AttributeError,
                ArithmeticError,
            ):
                return "Unscored error"
        return "Accepted" if ok else "Rejected"

    return verify


def check(checkout, run, port, report=None):
    if not 1 <= port <= 65535 or port == 8088:
        raise ValueError("Expected isolated benchmark port")
    if report is not None and report.exists():
        raise FileExistsError("Report already exists")
    summary = json.loads((run / "summary.json").read_bytes())
    raw = (run / "private/tasks.json").read_bytes()
    if summary["commit"] != PIN or sha(raw) != summary["private_tasks_sha256"]:
        raise ValueError("Wrong release or changed task ledger")
    selection = plan(inventory(checkout), summary["per_family"])
    verify = released_checker(checkout, port)
    lines = [
        "# Private conversion targets",
        "",
        (
            "Each arm was checked against the original server with an empty action history. "
            "Accepted means the released rule accepted that target. No model ran. "
            "A −1 marks an empty result window. Keep this file outside the candidate chart."
        ),
        "",
        "| Suite | Task | Chart | Transfer | Original target | Original rule | Adapted target | Adapted rule |",
        "|---|---|---|---|---|---|---|---|",
    ]
    counts = Counter()
    for (suite, task, expected), row in zip(selection, json.loads(raw), strict=True):
        if (suite, task["id"]) != (row["suite"], row["id"]):
            raise ValueError("Inventory mismatch")
        if expected["status"] != "selected":
            continue
        chart = row.get("chart", "—")
        status = row["status"]
        if not re.fullmatch(r"chart-[0-9]+|—", chart) or not re.fullmatch(
            r"[a-z_]+", status
        ):
            raise ValueError("Unexpected chart alias or status")
        cells = [suite, task["id"], chart, status]
        if "private_reference" not in row:
            counts["unresolved"] += 1
            reason = status.replace("_", " ")
            if suite == "new" and status == "reference_unresolved":
                try:
                    _context_time(task["context"])
                except ValueError:
                    reason = "Missing or ambiguous explicit clock"
            lines.append("| " + " | ".join(cells + [reason, "Unscored"] * 2) + " |")
            continue
        outcomes = []
        for arm in ("original", "adapted"):
            values = row["private_reference"][arm]
            if not isinstance(values, list) or not all(
                type(v) in (int, float) for v in values
            ):
                raise ValueError("Expected numeric target")
            result = json.dumps(values, allow_nan=False)
            outcome = verify(suite, task, result)
            outcomes.append(outcome)
            cells.extend([f"`{result}`", outcome])
        if "Unscored error" in outcomes:
            counts["unscored_error"] += 1
        elif "Rejected" in outcomes:
            counts["disagreed"] += 1
        else:
            counts["both_accepted"] += 1
        lines.append("| " + " | ".join(cells) + " |")
    if report is not None:
        with open(
            report,
            "x",
            encoding="utf-8",
            opener=lambda path, flags: os.open(path, flags, 0o600),
        ) as stream:
            stream.write("\n".join(lines) + "\n")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument(
        "--report",
        type=Path,
        help="Fresh private Markdown file containing expected answers",
    )
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    try:
        counts = check(args.checkout, args.run, args.port, args.report)
    except (
        RuntimeError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
        OSError,
        ImportError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(
            2,
            f"Check failed ({type(exc).__name__}). Verify checkout, run ledger and endpoint.\n",
        )
    print(json.dumps(counts, sort_keys=True))
    return int(not counts or set(counts) != {"both_accepted"})


if __name__ == "__main__":
    raise SystemExit(main())
