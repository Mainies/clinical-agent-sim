"""Matched development comparison using the same frozen task IDs and graders."""

import json
from collections import Counter
from contextlib import ExitStack
from datetime import UTC, datetime
from uuid import uuid4

from .mab2 import calculate, run_arm, schemas_for
from .mab2_mcp import session


def read_results(directory):
    rows = {}
    with (directory / "episodes.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            rows[row["id"]] = {
                key: row[key] for key in ("score", "status", "chart_reads")
            }
            rows[row["id"]]["turns"] = len(row["usage"])
    return rows


def paired(left, right, ids):
    changes = Counter()
    for key in ids:
        a = left.get(key, {}).get("score")
        b = right.get(key, {}).get("score")
        if a is None or b is None:
            changes["excluded"] += 1
        elif a == b:
            changes["both_pass" if a else "both_fail"] += 1
        else:
            changes["gained" if b else "lost"] += 1
    n = len(ids) - changes["excluded"]
    return {
        "paired": n,
        "delta_percentage_points": round(
            100 * (changes["gained"] - changes["lost"]) / n, 2
        )
        if n
        else None,
        **changes,
    }


def compare(args, model, system, source_hash, selected, tools, grade, http):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    parent = args.root / "runs/mab2" / stamp
    ids = [t["id"] for t in selected]
    results = {}
    failed = False
    schemas = schemas_for(tools)
    # Discover both contracts before spending any benchmark calls.
    with ExitStack() as stack:
        arms = {"direct": None}
        for name, flat in (("mcp", False), ("mcp-flat", True)):
            arms[name] = stack.enter_context(session(tools, calculate, schemas, flat))
        for arm, transport in arms.items():
            status, output = run_arm(
                args,
                model,
                system,
                source_hash,
                selected,
                tools,
                grade,
                http,
                arm=arm,
                transport=transport,
                parent=parent,
            )
            failed |= bool(status)
            results[arm] = read_results(output)
    comparisons = {
        f"{a} to {b}": paired(results[a], results[b], ids)
        for a, b in (("direct", "mcp"), ("mcp", "mcp-flat"), ("direct", "mcp-flat"))
    }
    metrics = {}
    for arm, rows in results.items():
        scored = [r for r in rows.values() if r["score"] is not None]
        metrics[arm] = {
            "passed": sum(r["score"] for r in scored),
            "scored": len(scored),
            "unscored_or_missing": len(ids) - len(scored),
            "reached_grader": sum(r["status"] == "graded" for r in scored),
            "invalid_call": sum(r["status"] == "invalid_call" for r in scored),
            "step_limit": sum(r["status"] == "step_limit" for r in scored),
            "missing_or_multiple_calls": sum(
                r["status"] == "missing_or_multiple_calls" for r in scored
            ),
            "passes_without_reads": sum(
                r["score"] and not r["chart_reads"] for r in scored
            ),
        }
        print(arm, metrics[arm])
    summary = {
        "arms": metrics,
        "suite": args.suite,
        "scheduled_per_arm": len(ids),
        "comparisons": comparisons,
        "tasks": {
            key: {arm: rows.get(key) for arm, rows in results.items()} for key in ids
        },
    }
    (parent / "comparison.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(comparisons, indent=2))
    print("Paired results", parent / "comparison.json")
    return int(failed)
