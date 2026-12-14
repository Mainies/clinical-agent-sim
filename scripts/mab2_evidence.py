"""Offline evidence receipts for paired trials. No chart store or answer key required.

A matching Observation means that a source with the requested code was represented.
Its timing, completeness, clinical interpretation and use in an answer are separate
questions. An empty page is a successful lookup and cannot prove clinical absence.
"""

from dataclasses import dataclass
from datetime import date

from clinical_sim.mab2_au_tasks import AGE, OBS_CODES
from clinical_sim.trace_review import review


@dataclass(frozen=True)
class Evidence:
    """Distinct tool-delivered references across returned requests and in the last one."""

    category: str
    status: str
    records: int
    last_records: int
    relevant: int
    last_relevant: int
    actions: int
    calls: int
    zero_read: bool
    invalid: int
    empty: int
    masked: int
    withheld: int
    unread_pages: int
    partial_views: int
    stop_reason: str
    notes: tuple[str, ...]


def _matches(record, task):
    if task == AGE:
        if record["resourceType"] != "Patient":
            return False
        try:
            value = record["birthDate"]
            return date.fromisoformat(value).isoformat() == value
        except (KeyError, TypeError, ValueError):
            return False
    return record["resourceType"] == "Observation" and any(
        coding.get("code") == OBS_CODES[task]
        for coding in record.get("code", {}).get("coding", [])
    )


def _matching_refs(event, task):
    result = event["result"]
    if "view" in result:
        # A projection's verified reads can include additional, undisplayed
        # dependencies. Only the row receipts can earn credit.
        records = [read["body"] for read in event["http"]]
    else:
        body = result["fhir"]
        records = (
            [entry["resource"] for entry in body.get("entry", [])]
            if body["resourceType"] == "Bundle"
            else [body]
        )
    return {
        record["resourceType"] + "/" + record["id"]
        for record in records
        if _matches(record, task)
    }


def analyse(events, suite, task_id):
    """Replay first, then count evidence in requests acknowledged by the provider.

    The paired trial has no carried or initial chart records. Older summaries
    without replayable receipts must be shown as unavailable by the caller.
    """
    events = list(events)
    replay = review(events)
    task = (suite, task_id.split("_")[0])
    if task != AGE and task not in OBS_CODES:
        raise ValueError("Unknown paired task")
    context = events[0]
    if (context.get("suite"), context.get("task_id")) != (suite, task_id):
        raise ValueError("Trace belongs to another task")
    opening = next((e for e in events if e["kind"] == "started"), {})
    if (
        not replay["audit"]
        or not opening.get("builtin_renderer")
        or opening.get("initial_records")
        or context.get("carried_sources")
    ):
        raise ValueError("Expected paired trial evidence receipts")

    results = {e["action"]: e for e in events if e["kind"] == "tool_result"}
    responses = [e for e in events if e["kind"] == "model_response"]
    last_call = responses[-1]["call"] if responses else None
    records, relevant, last_records, last_relevant = set(), set(), set(), set()
    reads = empty = 0
    for action in replay["actions"]:
        if action["outcome"] != "success":
            continue
        reads += 1
        if action["retrieved_resources"] == 0:
            empty += 1
        if not action["evidence_in_request"]:
            continue
        # Replay checked the built-in renderer's entire represented index,
        # including the exact text and call ID sent to the provider.
        event = results[action["action"]]
        refs = {row["reference"] for row in event["resources"]}
        source = results[event["recalled_from"]] if event.get("recalled_from") else event
        matched = refs & _matching_refs(source, task)
        records.update(refs)
        relevant.update(matched)
        if last_call in action["response_calls"]:
            last_records.update(refs)
            last_relevant.update(matched)

    target = "Full birth date" if task == AGE else "Matching observation"
    if not responses:
        category, status = "unknown", "No returned model request"
    elif last_relevant:
        category, status = "present", target + " in last request"
    elif relevant:
        category, status = "earlier", target + " in earlier requests only"
    else:
        category, status = "none", "No matching record delivered"

    issues = replay["audit"]["issues"]
    notes = []
    if not reads:
        notes.append("No successful chart lookup")
    if empty:
        notes.append(f"Empty pages ({empty})")
    for key, label in (
        ("input_error", "Invalid attempts"),
        ("http_error", "Rejected requests"),
        ("tool_failure", "Tool failures"),
        ("masked", "Masked results"),
        ("withheld", "Withheld results"),
        ("unread_pages", "Unopened page links"),
        ("partial_views", "Partial views"),
    ):
        if issues.get(key):
            notes.append(f"{label} ({issues[key]})")
    if replay["model_calls"] > len(responses):
        notes.append("Provider request failed")
    return Evidence(
        category=category,
        status=status,
        records=len(records),
        last_records=len(last_records),
        relevant=len(relevant),
        last_relevant=len(last_relevant),
        actions=len(replay["actions"]),
        calls=replay["model_calls"],
        zero_read=reads == 0,
        invalid=issues.get("input_error", 0),
        empty=empty,
        masked=issues.get("masked", 0),
        withheld=issues.get("withheld", 0),
        unread_pages=issues.get("unread_pages", 0),
        partial_views=issues.get("partial_views", 0),
        stop_reason=replay["stop_reason"],
        notes=tuple(notes),
    )
