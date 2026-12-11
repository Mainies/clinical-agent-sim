"""Private MedAgentBench task inventory and snapshot answer checks.

Never send a task dictionary to a model. Only instruction and context are prompt
fields. The reference calculation is a conversion check on a complete export.
It cannot reproduce server search, grade an action trace or prove conformance.
"""

import json
import math
import re
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from . import mab2
from .mab2_upstream import SUITES, _public_tasks

CONFIG = Path(__file__).resolve().parents[1] / "config/mab2-au-tasks.json"
SHA256 = {
    "original": "b6e89b2ef82f1bef27c5778a644a8a66c7b25738bbd6a48d03ab3e5182df6ca8",
    "new": "c1645ea5415b808fc3b2f0ba819dca85eff50eddf85a0863c515f7fe876b0d37",
}
OBS_CODES = {
    ("original", "task4"): "MG",
    ("original", "task6"): "GLU",
    ("original", "task7"): "GLU",
    ("new", "task3"): "HEARTRATE",
}
AGE = ("original", "task2")
CLOCK = datetime(2023, 11, 13, 10, 15, tzinfo=UTC)
UPDATED_LIMIT = datetime(2025, 1, 1, tzinfo=UTC)


def load_tasks(checkout: Path, suite: str) -> list[dict]:
    """Include every family in the denominator. Bind only read-only cases."""
    config = json.loads(CONFIG.read_bytes())
    if (
        config["version"] != 1
        or config["upstream_commit"] != mab2.PIN
        or suite not in SUITES
    ):
        raise ValueError("Unknown task map, upstream release or suite")
    mab2.checkout(checkout, fetch=False)
    path = (
        checkout
        / "medagentbench_v2/src/MedAgentBench/data/medagentbench"
        / SUITES[suite][0]
    )
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != SHA256[suite]:
        raise ValueError("Task file differs from reviewed release")
    rows = json.loads(raw)
    tasks = _public_tasks(rows)
    families = config["suites"][suite]
    for task, row in zip(tasks, rows, strict=True):
        family = task["id"].split("_")[0]
        rule = families[family]
        mode = rule["mode"]
        key = (suite, family)
        if mode not in {"read_only", "simulated_write", "unsupported"} or (
            (mode == "read_only") != (key in OBS_CODES or key == AGE)
        ):
            raise ValueError("Unreviewed task mode")
        mrn = row.get("eval_MRN") if mode == "read_only" else None
        if mode == "read_only" and (not isinstance(mrn, str) or not mrn):
            raise ValueError("Missing private patient binding")
        task.update(
            {k: rule[k] for k in ("mode", "resources", "label", "grading")}, mrn=mrn
        )
    return tasks


def _instant(value):
    try:
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is not None:
            return instant
    except (TypeError, ValueError):
        pass
    raise ValueError("Missing or ambiguous benchmark timestamp")


def _context_time(context):
    # Reviewed released prompts use a single offset-bearing clock. Reject the
    # malformed exception instead of importing the grader's unrelated default.
    clocks = re.findall(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?[+-]\d\d:\d\d", context
    )
    if len(clocks) != 1:
        raise ValueError("No unique explicit benchmark context time")
    return _instant(clocks[0])


def _mean(values):
    return sum(values) / len(values) if values else -1


def reference_value(suite: str, task: dict, records: list[dict]) -> list:
    """Private expected finish values for conversion parity, in source units.

    Caller verifies export completeness and preserves local codes, units,
    source clocks and original patient IDs. Two empty searches can agree even
    when both exports are incomplete.
    """
    key = (suite, task["id"].split("_")[0])
    mrn = task.get("mrn")
    if not mrn or (key != AGE and key not in OBS_CODES):
        raise ValueError("Not a scoped read-only family")
    patients = [r for r in records if r["resourceType"] == "Patient"]
    if len(patients) != 1 or patients[0].get("id") != mrn:
        raise ValueError("Missing or ambiguous patient")
    if key == AGE:
        try:
            born = date.fromisoformat(patients[0].get("birthDate"))
        except (TypeError, ValueError):
            raise ValueError("Age requires full date of birth") from None
        birthday_pending = (born.month, born.day) > (CLOCK.month, CLOCK.day)
        return [CLOCK.year - born.year - birthday_pending]

    now = _context_time(task["context"]) if suite == "new" else CLOCK
    samples = []
    for row in records:
        if row["resourceType"] != "Observation":
            continue
        if row.get("subject", {}).get("reference") != f"Patient/{mrn}":
            raise ValueError("Observation outside the selected chart")
        codes = [c.get("code") for c in row.get("code", {}).get("coding", [])]
        if OBS_CODES[key] not in codes:
            continue
        if suite == "new":
            updated = row.get("meta", {}).get("lastUpdated")
            if updated is not None and _instant(updated) > UPDATED_LIMIT:
                continue
        stamp = _instant(row.get("effectiveDateTime"))
        value = row.get("valueQuantity", {}).get("value")
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Expected numeric benchmark observation")
        samples.append((stamp, value))

    if suite == "new":
        return [
            _mean([v for t, v in samples if now - timedelta(hours=h) <= t <= now])
            for h in (6, 12)
        ]
    if key[1] in ("task4", "task6"):
        # The published rules impose a lower bound only. Do not silently
        # change the comparison to a clinically bounded as-of snapshot.
        samples = [(t, v) for t, v in samples if t >= now - timedelta(days=1)]
    if key[1] == "task6":
        return [_mean([v for _, v in samples])]
    if not samples:
        return [-1]
    latest = max(t for t, _ in samples)
    values = {v for t, v in samples if t == latest}
    if len(values) != 1:
        raise ValueError("Latest tied values depend on server order")
    return [values.pop()]
