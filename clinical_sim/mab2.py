"""Serial, local Chat Completions adaptation of Chen et al. MedAgentBench v2."""

import argparse
import ast
import hashlib
import json
import math
import operator
import os
import subprocess
from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import requests

from .mab2_budget import continuation, reasoning, verify_history

PIN = "46c93f39bd8679af35790eaaa5dd41bc067024a0"
REMOTE = "https://github.com/ericoericochen/medagentbenchv2.git"
FHIR = "http://localhost:8080/fhir/"
STEPS = 8


def checkout(path, fetch):
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        subprocess.run(
            ["git", "-C", str(path), "fetch", "--depth=1", REMOTE, PIN], check=True
        )
        subprocess.run(
            ["git", "-C", str(path), "checkout", "--detach", PIN], check=True
        )

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(path), *args], text=True
        ).strip()

    if (
        not path.exists()
        or git("rev-parse", "HEAD") != PIN
        or git("status", "--porcelain")
    ):
        raise RuntimeError(
            "Need clean pinned MedAgentBenchV2 checkout. Run mab2 fetch in a fresh root."
        )


def select(tasks, count):
    families = defaultdict(list)
    for task in tasks:
        families[int(task["id"].split("_")[0].removeprefix("task"))].append(task)
    if set(families) != set(range(1, 11)) or any(
        len(v) < count for v in families.values()
    ):
        raise ValueError("Incomplete benchmark families")
    selected = [families[f][i] for i in range(count) for f in sorted(families)]
    if len({t["id"] for t in selected}) != len(selected):
        raise ValueError("Duplicate task IDs")
    return selected


# Never execute the upstream calculator's model-generated Python.
CALC = {
    "name": "calculator",
    "description": "Numeric arithmetic with + - * / and parentheses only.",
    "parameters": {
        "type": "object",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
        "additionalProperties": False,
    },
}


def calculate(expression):
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
    }

    def number(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            result = node.value
        elif isinstance(node, ast.UnaryOp) and isinstance(
            node.op, (ast.USub, ast.UAdd)
        ):
            result = (-1 if isinstance(node.op, ast.USub) else 1) * number(node.operand)
        elif isinstance(node, ast.BinOp) and type(node.op) in ops:
            result = ops[type(node.op)](number(node.left), number(node.right))
        else:
            raise ValueError("Unsupported arithmetic")
        if not math.isfinite(result):
            raise ValueError("Nonfinite result")
        return result

    if not isinstance(expression, str) or len(expression) > 256:
        raise ValueError("Invalid expression")
    return number(ast.parse(expression, mode="eval").body)


class BenchmarkHTTP(requests.Session):
    """Dedicated transport for the pinned tools and grader. Never persist orders."""

    def __init__(self):
        super().__init__()
        self.trust_env = False
        self.events = []
        self.stage = "check"

    def send(self, request, **kwargs):
        url = urlsplit(request.url)
        event = {"method": request.method, "url": request.url, "failed": True}
        event["stage"] = self.stage
        self.events.append(event)
        resource = url.path.removeprefix("/fhir/").strip("/")
        if (
            url.scheme != "http"
            or url.netloc not in ("localhost:8080", "127.0.0.1:8080")
            or not url.path.startswith("/fhir/")
            or not resource.isalpha()
        ):
            raise ValueError("Unexpected benchmark endpoint")
        if request.method == "POST" and resource in (
            "Observation",
            "MedicationRequest",
            "ServiceRequest",
        ):
            event.update(simulated=True, body=json.loads(request.body), failed=False)
            response = requests.Response()
            response.status_code = 200
            response._content = b'{"simulated":true,"persisted":false}'
            return response
        if request.method != "GET":
            raise ValueError("Unexpected benchmark method")
        kwargs.update(timeout=30, proxies={}, allow_redirects=False)
        response = super().send(request, **kwargs)
        if (
            response.status_code != 200
            or response.json().get("resourceType") != "Bundle"
        ):
            raise RuntimeError("Expected FHIR search Bundle")
        event.update(failed=False, status=response.status_code)
        # The upstream utility returns a dict only for this exact header,
        # but both reference implementations parse the returned text.
        if response.headers.get("Content-Type") == "application/json":
            response.headers["Content-Type"] = "application/fhir+json"
        return response


class ContextLimitError(RuntimeError):
    """The server rejected the request before generation because it exceeded context."""


class Model:
    def __init__(self, port, name):
        self.base = f"http://127.0.0.1:{port}/v1"
        self.name = name
        self.thinking = False
        self.history_field = "reasoning"
        self.timeout = 180
        self.max_tokens = 1024
        self.served_context = None
        self.http = requests.Session()
        self.http.trust_env = False
        if key := os.getenv("MAB2_API_KEY"):
            self.http.headers["Authorization"] = "Bearer " + key

    def request(self, route, payload=None):
        response = self.http.request(
            "GET" if payload is None else "POST",
            self.base + route,
            json=payload,
            allow_redirects=False,
            timeout=self.timeout if payload is not None else 30,
        )
        if response.status_code != 200:
            if response.status_code == 400 and any(
                marker in response.text.lower() for marker in
                ("maximum context length", "context_length_exceeded", "exceeds the context window",
                 "exceeds the available context", "exceed the model's context length")
            ):
                raise ContextLimitError("Model request exceeds context")
            raise RuntimeError(f"Local model HTTP {response.status_code} on {route}")
        return response.json()

    def context_limit(self):
        matches = [m for m in self.request("/models")["data"] if m["id"] == self.name]
        if len(matches) != 1:
            raise RuntimeError("Configured model is not uniquely advertised")
        return matches[0].get("max_model_len")

    def payload(self, messages, schemas):
        return dict(model=self.name, messages=messages, tools=schemas, temperature=0,
                    parallel_tool_calls=False, max_tokens=self.max_tokens,
                    chat_template_kwargs={"enable_thinking": self.thinking})

    def chat(self, messages, schemas):
        return self.request("/chat/completions", self.payload(messages, schemas))


def schemas_for(tools):
    functions = []
    for tool in tools.values():
        schema = tool.json_schema().copy()
        schema.pop("type")
        functions.append(schema)
    return [{"type": "function", "function": f} for f in functions + [CALC]]


def check(model, tools, schemas=None):
    names = [item["id"] for item in model.request("/models")["data"]]
    if model.name not in names:
        raise RuntimeError(f"Model ID mismatch. Served IDs: {names}")
    probe = [
        {
            "role": "user",
            "content": "First call calculator with 730+1. Then call finish with the result as a one-element numeric list. Do nothing else.",
        }
    ]
    schemas = schemas or schemas_for(tools)
    observed = False
    for expected in ("calculator", "finish"):
        reply = model.chat(probe, schemas)
        message = reply["choices"][0]["message"]
        observed |= bool(reasoning(message))
        calls = reply["choices"][0]["message"].get("tool_calls") or []
        if len(calls) != 1 or calls[0]["function"]["name"] != expected:
            raise RuntimeError(
                f"Synthetic {expected} call failed. Check tool parsing and template."
            )
        args = json.loads(calls[0]["function"]["arguments"])
        if expected == "calculator":
            if calculate(**args) != 731:
                raise RuntimeError("Unexpected synthetic calculation")
            probe.extend(
                [
                    continuation(model, message),
                    {"role": "tool", "tool_call_id": calls[0]["id"], "content": "731"},
                ]
            )
            if model.thinking:
                verify_history(model, probe, schemas)
                probe[-2] = continuation(model, message)
        elif args.get("value") != [731]:
            raise RuntimeError("Unexpected synthetic finish value")
    if model.thinking and not observed:
        raise RuntimeError("Neither synthetic tool turn returned a reasoning field with thinking enabled. "
                           "Check the served template and reasoning parser before comparing budgets.")


def adapt_prompt(prompt):
    start = prompt.index("You have access to the following tools:")
    end = prompt.index("ALWAYS use", start)
    return (
        prompt[:start] + "Use the supplied function schemas. Call one tool per turn. "
        "Create calls record proposed actions without modifying the chart. "
        "The calculator supports numeric + - * / and parentheses only.\n\n"
        + prompt[end:]
    )


def episode(model, system, task, tools, grade, http, transport=None):
    from .mab2_mcp import execute

    prompt = "<instruction>\n" + task["instruction"] + "\n</instruction>\n"
    if task.get("context"):
        prompt += "<context>\n" + task["context"] + "\n</context>\n"
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    history = list(messages)
    trace, traffic, usage = [], [], []
    http.events = traffic
    http.cookies.clear()
    model.http.cookies.clear()
    row = {
        "id": task["id"],
        "messages": messages,
        "trace": trace,
        "http": traffic,
        "usage": usage,
        "score": None,
        "status": "unscored",
        "stage": "setup",
    }
    try:
        schemas = transport[0] if transport else schemas_for(tools)
        for _ in range(STEPS):
            row["stage"] = "model"
            started = monotonic()
            reply = model.chat(history, schemas)
            choice = reply["choices"][0]
            usage.append(
                {
                    "seconds": monotonic() - started,
                    "tokens": reply.get("usage"),
                    "stop": choice.get("finish_reason"),
                    "reasoning_present": bool(reasoning(choice["message"])),
                }
            )
            calls = choice["message"].get("tool_calls") or []
            history.append(continuation(model, choice["message"]))
            messages.append({"role": "assistant", "content": None, "tool_calls": calls})
            if len(calls) != 1:
                row.update(status="missing_or_multiple_calls", score=False)
                return row
            call = calls[0]
            name = call["function"]["name"]
            cid = call["id"]
            row["stage"] = "arguments"
            try:
                args = json.loads(call["function"]["arguments"])
            except (ValueError, TypeError) as exc:
                row.update(status="invalid_call", score=False, error=type(exc).__name__)
                return row
            row["stage"] = "tool"
            http.stage = "tool"
            response = (
                transport[1](name, args)
                if transport
                else execute(tools, calculate, name, args)
            )
            trace.append(
                {
                    "type": "tool_call",
                    "name": name,
                    "arguments": response.get("arguments", args),
                    "call_id": cid,
                }
            )
            if "invalid" in response:
                row.update(
                    stage="arguments",
                    status="invalid_call",
                    score=False,
                    error=response["invalid"],
                )
                return row
            result = response["result"]
            trace.append({"type": "tool_output", "output": result, "call_id": cid})
            messages.append(
                {"role": "tool", "tool_call_id": cid, "content": str(result)}
            )
            history.append(messages[-1])
            if name == "finish":
                trace.append({"type": "finish", "value": result})
                row["stage"] = "grader"
                http.stage = "grader"
                row["graded_at"] = datetime.now(UTC).isoformat()
                passed = grade(task, trace)
                if type(passed) is not bool or any(e["failed"] for e in traffic):
                    raise RuntimeError("Incomplete grading")
                row.update(status="graded", score=passed)
                return row
        row.update(status="step_limit", score=False)
    except Exception as exc:  # noqa: BLE001 - isolate upstream failures at the episode boundary
        row["error"] = type(exc).__name__
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    from . import mab2_trace

    mab2_trace.options(
        commands.add_parser("trace", help="Read local model calls and chart results")
    )
    reader = commands.add_parser("review", help="Build a private browser review of saved episodes")
    reader.add_argument("--run", type=Path, help="Single run or comparison directory (default latest)")
    reader.add_argument("--open", action="store_true", help="Open in the local desktop browser")
    commands.add_parser("fetch")
    review = commands.add_parser(
        "report", help="Inspect the latest saved run or a run directory offline"
    )
    review.add_argument("directory", nargs="?", type=Path)
    sweep = commands.add_parser("sweep", help="Five matched context, generation and prompt conditions")
    sweep.add_argument("--budget", action="store_true", help="Matched 64K/128K thinking and generation sweep")
    sweep.add_argument("--resume", type=Path, help="Continue a matching budget sweep directory")
    sweep.add_argument("--model", default="google/medgemma-2-26B-A4B-it")
    sweep.add_argument("--port", type=int, default=8000)
    sweep.add_argument("--suite", choices=("original", "new"), default="original")
    sweep.add_argument("--interface", choices=mab2_trace.ARMS, default="mcp-flat")
    sweep.add_argument("--per-family", type=int, choices=range(1,31), default=1)
    sweep.add_argument("--manage-server", action="store_true", required=True,
                       help="Allow the GB10 launcher to replace its own model container at context changes")
    for action in ("check", "run", "compare"):
        sub = commands.add_parser(action)
        sub.add_argument("--model", required=True)
        sub.add_argument("--port", type=int, default=8000)
        sub.add_argument("--suite", choices=("original", "new"), default="original")
        if action in ("run", "compare"):
            sub.add_argument("--per-family", type=int, choices=range(1, 31), default=1)
    args = parser.parse_args()
    if args.action == "review":
        from .mab2_reader import build
        return build(args)
    if args.action == "trace":
        return mab2_trace.show(args)
    if args.action == "report":
        from .mab2_report import report

        return report(args.root, args.directory, checkout, PIN)
    os.umask(0o077)
    path = args.root / "benchmarks/MedAgentBenchV2"
    checkout(path, args.action == "fetch")
    if args.action == "fetch":
        print("Verified", PIN)
        return
    from .mab2_upstream import load

    http = BenchmarkHTTP()
    system, tasks, tools, grade = load(path, args.suite, http=http)
    model = Model(args.port, args.model)
    selected = select(tasks, getattr(args, "per_family", 1))
    bundle = http.get(FHIR + "Patient", params={"_count": 1}).json()
    if not bundle.get("entry"):
        raise RuntimeError("Empty benchmark FHIR server")
    if args.action == "sweep":
        from .mab2_sweep import sweep
        return sweep(args, model, system, selected, tools, grade, http)
    source_hash = hashlib.sha256(system.encode()).hexdigest()
    system = adapt_prompt(system)
    model.served_context = model.context_limit()
    check(model, tools)
    print(
        "Synthetic tool loop and FHIR search passed. Use only the isolated benchmark database."
    )
    if args.action == "check":
        return
    if args.action == "compare":
        from .mab2_compare import compare

        return compare(args, model, system, source_hash, selected, tools, grade, http)
    status, _ = run_arm(args, model, system, source_hash, selected, tools, grade, http)
    return status


def saved_episodes(path, ids):
    """Accept only an ordered prefix. Archive an interrupted final write before retrying."""
    if not path.exists():
        return 0
    count = 0
    with path.open("rb+") as stream:
        while True:
            offset = stream.tell()
            line = stream.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                backup = path.with_name(f"interrupted-{uuid4().hex}.private.bin")
                with backup.open("xb") as out:
                    out.write(line)
                stream.truncate(offset)
                break
            if count >= len(ids) or json.loads(line)["id"] != ids[count]:
                raise ValueError("Saved episodes do not match scheduled task order")
            count += 1
    return count


def run_arm(
    args,
    model,
    system,
    source_hash,
    selected,
    tools,
    grade,
    http,
    *,
    arm="direct",
    transport=None,
    parent=None,
    cell=None,
    prompt_version="original",
    resume=False,
):
    output = (
        parent / (cell or arm)
        if parent is not None
        else (
            args.root
            / "runs/mab2"
            / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
        )
    )
    output.mkdir(parents=True, mode=0o700, exist_ok=resume)
    print(output, flush=True)
    manifest = {
        "protocol": "chen-v2-local-adapted-1",
        "upstream": PIN,
        "model": args.model,
        "source_prompt_sha256": source_hash,
        "prompt_sha256": hashlib.sha256(system.encode()).hexdigest(),
        "port": args.port,
        "suite": args.suite,
        "steps": STEPS,
        "memory": False,
        "history": "full episode messages, reset between tasks",
        "prompt_version": prompt_version,
        "cell": cell,
        "context_limit": model.served_context,
        "max_tokens": model.max_tokens,
        "thinking": model.thinking,
        "history_field": model.history_field if model.thinking else None,
        "request_timeout_seconds": model.timeout,
        "temperature": 0,
        "parallel_tool_calls": False,
        "writes": "simulated",
        "tasks": [t["id"] for t in selected],
        "arm": arm,
        "tools": transport[0] if transport else schemas_for(tools),
    }
    pin = output / "manifest.json"
    if resume and pin.exists():
        if json.loads(pin.read_text()) != json.loads(json.dumps(manifest)):
            raise ValueError("Saved condition differs from the requested run")
    else:
        with pin.open("x") as stream:
            json.dump(manifest, stream, indent=2)
    counts = Counter({"pass": 0, "fail": 0, "unscored": 0})
    without_reads = Counter()
    families = defaultdict(Counter)

    def account(row):
        family = row["id"].split("_")[0]
        if row["score"] and not row["chart_reads"]:
            without_reads[family] += 1
        outcome = {True: "pass", False: "fail", None: "unscored"}[row["score"]]
        counts[outcome] += 1
        families[family][outcome] += 1
        return outcome

    path = output / "episodes.jsonl"
    previous = saved_episodes(path, manifest["tasks"]) if resume else 0
    if previous:
        with path.open() as stream:
            for line in stream:
                account(json.loads(line))
    mode = "a" if resume else "x"
    with (
        path.open(mode) as log,
        (output / "upstream.log").open(mode) as private,
    ):
        for task in selected[previous:]:
            with redirect_stdout(private), redirect_stderr(private):
                row = episode(model, system, task, tools, grade, http, transport)
            row["chart_reads"] = sum(
                e["stage"] == "tool" and e["method"] == "GET" and not e["failed"]
                for e in row["http"]
            )
            print(json.dumps(row, default=str), file=log, flush=True)
            outcome = account(row)
            print(
                row["id"],
                outcome,
                row["stage"],
                row["status"],
                row.get("error", ""),
                flush=True,
            )
            if (outcome == "unscored" and row["stage"] == "model"
                    and row.get("error") != "ContextLimitError"):
                break
    counts["not_run"] = len(selected) - sum(counts.values())
    print(dict(counts), "passes without chart reads", sum(without_reads.values()))
    (output / "summary.json").write_text(
        json.dumps(
            {
                "totals": counts,
                "families": families,
                "passes_without_reads": without_reads,
            },
            indent=2,
        )
    )
    return int(bool(counts["unscored"] or counts["not_run"])), output


if __name__ == "__main__":
    raise SystemExit(main())
