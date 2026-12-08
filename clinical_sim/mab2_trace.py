"""Read saved candidate exchanges locally. Never execute a proposed action."""

import json
from pathlib import Path
from textwrap import indent

ARMS = ("direct", "mcp", "mcp-flat")


def options(parser):
    parser.add_argument("task", nargs="?", help="Task family number or exact task ID")
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument(
        "--multiple", action="store_true", help="Only episodes proposing a batch"
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Include system prompt and unabridged tool replies",
    )
    parser.add_argument(
        "--run", type=Path, help="Saved run or comparison directory (default latest)"
    )


def display(value):
    # Never interpret escape sequences embedded in model or chart text.
    text = value if isinstance(value, str) else json.dumps(value, indent=2)
    return "".join(c if c.isprintable() or c == "\n" else repr(c)[1:-1] for c in text)


def arguments(call, schemas):
    from jsonschema import Draft202012Validator

    fn = call.get("function", {})
    name = fn.get("name", "?")
    try:
        args = json.loads(fn.get("arguments"))
    except (ValueError, TypeError):
        return name, display(fn.get("arguments")), "malformed JSON", None
    issues = []
    if name not in schemas:
        issues.append("unknown tool")
    else:
        for error in Draft202012Validator(schemas[name]).iter_errors(args):
            path = ".".join(map(str, error.absolute_path)) or "arguments"
            issues.append(
                f"{path} ({type(error.instance).__name__}) failed {error.validator}"
            )
    return (
        name,
        display(args),
        ", ".join(issues),
        (name, json.dumps(args, sort_keys=True)),
    )


def render(row, arm, schemas, full):
    messages = row["messages"]
    score = {True: "PASS", False: "FAIL", None: "UNSCORED"}[row["score"]]
    print(f"\n{arm}   {score}   {row['status']}   {row.get('error', '')}")
    seen = {}
    turn = 0
    for index, message in enumerate(messages):
        if message["role"] == "system" and full:
            print(display(message["content"]))
        if message["role"] != "assistant":
            continue
        turn += 1
        usage = row.get("usage", [])
        meta = usage[turn - 1] if turn <= len(usage) else {}
        calls = message.get("tool_calls") or []
        print(
            f"  Turn {turn}   stop={display(meta.get('stop') or '?')}   calls={len(calls)}"
        )
        if not calls:
            print("    No structured call. Assistant text was not retained.")
        if len(calls) > 1:
            print("    Batch rejected before dispatch. None of these calls ran.")
        for number, call in enumerate(calls, 1):
            name, body, issues, key = arguments(call, schemas)
            repeat = ""
            if key is not None:
                if key in seen:
                    repeat = f"   same arguments as {seen[key]}"
                else:
                    seen[key] = f"{turn}.{number}"
            print(f"    {turn}.{number} {display(name)}{repeat}")
            print(indent(body, "        "))
            if issues:
                print("        Saved schema check:", display(issues))
            if len(calls) != 1:
                continue
            following = messages[index + 1] if index + 1 < len(messages) else {}
            if following.get("role") != "tool" or following.get(
                "tool_call_id"
            ) != call.get("id"):
                print(
                    "        Rejected arguments."
                    if row["status"] == "invalid_call"
                    else "        No matching tool result recorded."
                )
                continue
            text = display(following["content"])
            if not full and len(text) > 400:
                text = text[:400] + " … [use --full]"
            print(
                "        Returned"
                + (" (simulated order)" if name.endswith("_create") else "")
            )
            print(indent(text, "        "))


def saved_paths(args):
    root = args.root / "runs/mab2"
    directory = args.run
    if directory is None:
        runs = sorted(
            p
            for p in root.glob("*")
            if (p / "episodes.jsonl").exists()
            or (p / "sweep.json").exists()
            or any((p / arm / "episodes.jsonl").exists() for arm in ARMS)
        )
        if not runs:
            raise SystemExit("No saved benchmark runs found.")
        directory = runs[-1]
    if (directory / "sweep.json").exists():
        from .mab2_sweep import CELLS
        return directory, [directory / label for label, *_ in CELLS]
    paths = (
        [directory / a for a in ARMS]
        if any((directory / arm).is_dir() for arm in ARMS)
        else [directory]
    )
    return directory, paths


def show(args):
    directory, paths = saved_paths(args)
    print("Local trace contains chart values. Keep it on this machine.")
    print("Run", directory)
    # Index byte offsets so a full comparison never needs to fit in memory.
    groups = {}
    for path in paths:
        log = path / "episodes.jsonl"
        if not log.exists():
            continue
        manifest = json.loads((path / "manifest.json").read_text())
        arm = manifest.get("arm", "direct")
        if args.arm and args.arm != arm:
            continue
        schemas = {
            t["function"]["name"]: t["function"]["parameters"]
            for t in manifest["tools"]
        }
        with log.open("rb") as stream:
            while True:
                offset = stream.tell()
                line = stream.readline()
                if not line or not line.endswith(b"\n"):
                    break
                row = json.loads(line)
                key = row["id"]
                if args.task and args.task not in (
                    key,
                    key.split("_")[0].removeprefix("task"),
                ):
                    continue
                if args.multiple and not any(
                    len(m.get("tool_calls") or []) > 1 for m in row["messages"]
                ):
                    continue
                groups.setdefault(key, []).append((log, offset, manifest.get("cell") or arm, schemas))
    if not groups:
        raise SystemExit("No matching completed episodes. Check the run, task and arm.")
    for key, records in groups.items():
        print("\n" + "=" * 64 + "\n" + display(key))
        last_prompt = None
        for log, offset, arm, schemas in records:
            with log.open("rb") as stream:
                stream.seek(offset)
                row = json.loads(stream.readline())
            prompt = next(
                (m["content"] for m in row["messages"] if m["role"] == "user"), ""
            )
            if prompt != last_prompt:
                print(display(prompt))
                last_prompt = prompt
            render(row, arm, schemas, args.full)
