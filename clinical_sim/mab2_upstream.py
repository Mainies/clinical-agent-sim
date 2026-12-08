"""Bind the pinned MedAgentBench releases to a single-process local runner.

Only task instructions and context may be sent to the model. The caller owns
transport isolation, simulated writes and checking that each tool succeeded
before recording a tool_output (the upstream wrapper assumes acceptance).
"""

import json
import sys
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

# The filename test_data_v2 refers to the expanded original benchmark.
SUITES = {
    "original": ("test_data_v2.json", "refsol"),
    "new": ("new_patient_tasks.json", "new_refsol"),
}
FHIR_TOOLS = (
    "patient_search",
    "vitals_search",
    "observation_search",
    "medication_request_search",
    "medication_request_create",
    "service_request_create",
    "vitals_create",
    "procedure_search",
    "condition_search",
)


@contextmanager
def _transport(module, http):
    # The serial runner owns these imports. Restore them between episodes
    # so a later suite cannot accidentally use an earlier session.
    previous = module.requests
    module.requests = http
    try:
        yield
    finally:
        module.requests = previous


def _tool(name, base, http):
    module = import_module(f"src.tool.{name}")
    tool = module.create(base)

    def process(args):
        with _transport(module, http):
            return tool(args)

    return replace(tool, process=process)


def _require_patient(http, api, mrn):
    # A missing chart can otherwise pass a rule that expects no order.
    response = http.get(api + "Patient", params={"identifier": mrn}, timeout=30)
    response.raise_for_status()
    bundle = response.json()
    entries = bundle.get("entry", [])
    if len(entries) == 1 and bundle.get("total", 1) == 1:
        patient = entries[0]["resource"]
        # Reference rules use Patient/{MRN} and patient={MRN} directly.
        if patient.get("resourceType") == "Patient" and patient.get("id") == mrn:
            return
    raise RuntimeError("Benchmark patient missing, ambiguous or mismatched")


def _public_tasks(rows):
    tasks = [
        {key: row[key] for key in ("id", "instruction", "context")} for row in rows
    ]
    counts = Counter(task["id"].split("_")[0] for task in tasks)
    if (
        counts != {f"task{i}": 30 for i in range(1, 11)}
        or len({t["id"] for t in tasks}) != 300
    ):
        raise ValueError("Expected 30 distinct tasks in each of ten families")
    return tasks


def load(
    path: Path, suite: str, *, http, fhir_base: str = "http://localhost:8080/fhir/"
):
    """Return frozen prompt, public tasks, callable tools and a private grader.

    Import upstream's own trace conversion and suite-specific rule functions.
    Never instantiate its model client, memory updater or calculator.
    """
    if not __debug__:
        raise RuntimeError("Upstream graders require Python assertions enabled")
    if suite not in SUITES:
        raise ValueError("Expected original or new")
    filename, grader_name = SUITES[suite]
    root = path.resolve() / "medagentbench_v2"
    src = root / "src"
    prompt = (src / "prompts/system_nomemory.txt").read_text(encoding="utf-8")
    if prompt.count("<memory>") != 1 or "<memory>\n</memory>" not in prompt:
        raise ValueError("Expected an empty memory block")
    data = src / "MedAgentBench/data/medagentbench" / filename
    rows = json.loads(data.read_text(encoding="utf-8"))
    tasks = _public_tasks(rows)
    private = {row["id"]: row for row in rows}

    # Upstream uses absolute src.tool imports and relative imports together.
    # Never mix cached modules from a different benchmark checkout.
    base = fhir_base.rstrip("/")
    sys.path.insert(0, str(root))
    try:
        if Path(import_module("src").__file__ or "").resolve() != src / "__init__.py":
            raise RuntimeError("Another src package is loaded. Run in a fresh process.")
        wrapper_cls = import_module("src.wrapper").MedAgentBenchWrapper
        graders = import_module(f"src.medagentbenchevals.{grader_name}")
        utils = import_module("src.medagentbenchevals.utils")
        tools = [_tool(name, base, http) for name in FHIR_TOOLS]
        tools.append(import_module("src.tool.finish").create())
    finally:
        sys.path.remove(str(root))

    # The tools append '/Resource', whereas graders concatenate 'Resource'.
    api = base + "/"
    wrapper = wrapper_cls(SimpleNamespace(fhir_api_base=api))

    def grade(task: dict, trace: list[dict]) -> bool:
        if not trace or trace[-1]["type"] != "finish":
            raise ValueError("Cannot grade an incomplete trace")
        row = private[task["id"]]
        family = row["id"].split("_")[0]
        # Two original identifier lookups omit eval_MRN. Their private
        # single-value reference is the expected patient identifier.
        mrn = row.get("eval_MRN")
        if not mrn and suite == "original" and family == "task1":
            (mrn,) = row["sol"]
        if not mrn:
            raise ValueError("Missing private benchmark patient identifier")
        _require_patient(http, api, str(mrn))
        rule = getattr(graders, family)
        result = wrapper._to_task_result(
            SimpleNamespace(value=trace[-1]["value"], trace=trace)
        )
        # Several upstream rules print private reference answers.
        with _transport(utils, http), redirect_stdout(None):
            passed = rule(row, result, api)
        if not isinstance(passed, bool):
            raise TypeError("Upstream grader returned no binary judgement")
        return passed

    return prompt, tasks, {tool.name: tool for tool in tools}, grade
