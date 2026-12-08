"""Inspect saved benchmark decisions locally without printing chart or argument values."""

import json
import re
from collections import Counter

from pydantic import ValidationError


def fields(schema):
    """Only print field names declared by the pinned tool, never arbitrary JSON keys."""
    names = set()
    if isinstance(schema, dict):
        names.update(schema.get("properties", {}))
        for child in schema.values():
            names.update(fields(child))
    elif isinstance(schema, list):
        for child in schema:
            names.update(fields(child))
    return names


def invalid(function, tools, flat=False):
    from .mab2_mcp import canonical

    name = function.get("name")
    try:
        args = json.loads(function["arguments"])
    except (ValueError, TypeError, KeyError):
        return "malformed JSON"
    if name == "calculator":
        return "unsupported calculation or arguments"
    if name not in tools:
        return "unknown tool"
    model = tools[name].input_schema
    allowed = fields(model.model_json_schema())
    try:
        model.model_validate(canonical(name, args, flat))
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_input=False, include_context=False):
            path = ".".join(str(k) if k in allowed else "*" for k in error["loc"])
            kind = error["type"]
            issues.append(f"{path or 'root'}={kind}")
        return ", ".join(issues[:8])
    except (KeyError, ValueError):
        return "expected flat arguments including explanation"
    return "valid on replay, inspect version or dispatch"


def describe(row, tools, flat=False):
    turns = [
        m.get("tool_calls") or [] for m in row["messages"] if m["role"] == "assistant"
    ]
    names = set(tools) | {"calculator"}
    sequence = []
    seen = set()
    repeats = 0
    for calls in turns:
        labels = []
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name")
            labels.append(name if name in names else "unknown")
            try:
                key = (name, json.dumps(json.loads(fn["arguments"]), sort_keys=True))
            except (KeyError, ValueError, TypeError):
                continue
            repeats += int(key in seen)
            seen.add(key)
        sequence.append("+".join(labels) or "no_call")
    status = row["status"]
    detail = ""
    if status == "graded":
        outcome = "pass" if row["score"] else "grader_rejected"
    elif status == "missing_or_multiple_calls":
        outcome = "multiple_calls" if turns[-1] else "no_call"
    elif status == "invalid_call":
        outcome = status
        detail = invalid(turns[-1][0].get("function", {}), tools, flat)
    elif status == "step_limit":
        outcome = status
    else:
        outcome = "unscored"
    stop = (row.get("usage") or [{}])[-1].get("stop")
    if stop not in ("stop", "length", "tool_calls", "content_filter", "function_call"):
        stop = "unknown"
    family = row["id"].split("_")[0]
    if not re.fullmatch(r"task(?:[1-9]|10)", family):
        family = "unknown"
    reads = int(row.get("chart_reads", 0))
    return outcome, (
        f"{family} {outcome} {detail} | reads={reads} repeated_calls={repeats} "
        f"stop={stop} | {' > '.join(sequence)}"
    )


def report(root, directory, checkout, pin):
    from .mab2_upstream import load

    if directory is None:
        runs = sorted(
            p
            for p in (root / "runs/mab2").glob("*")
            if any((p / name).exists() for name in ("episodes.jsonl", "direct/episodes.jsonl", "sweep.json"))
        )
        if not runs:
            raise SystemExit("No saved MedAgentBench v2 runs found.")
        directory = runs[-1]
    if (directory / "sweep.json").exists():
        from .mab2_sweep import labels
        for label in labels():
            if (directory / label / "episodes.jsonl").exists():
                print("Condition", label)
                report(root, directory / label, checkout, pin)
        contrasts = directory / "contrasts.json"
        if contrasts.exists():
            print(contrasts.read_text())
        return
    if (directory / "direct").is_dir():
        for arm in ("direct", "mcp", "mcp-flat"):
            if (directory / arm / "episodes.jsonl").exists():
                report(root, directory / arm, checkout, pin)
        return
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["upstream"] != pin or manifest["suite"] not in ("original", "new"):
        raise SystemExit("Unsupported benchmark revision or suite.")
    path = root / "benchmarks/MedAgentBenchV2"
    checkout(path, False)
    # No transport, dispatch or grading. Only the input validators are used.
    _, _, tools, _ = load(path, manifest["suite"], http=None)
    counts = Counter()
    arm = manifest.get("arm", "direct")
    print("Suite", manifest["suite"], arm)
    with (directory / "episodes.jsonl").open() as log:
        for line in log:
            row = json.loads(line)
            outcome, description = describe(row, tools, arm == "mcp-flat")
            counts[outcome] += 1
            print(description)
    print("Recorded", sum(counts.values()), "of", len(manifest["tasks"]), dict(counts))
