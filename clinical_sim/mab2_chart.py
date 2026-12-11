"""Patient-bound MedAgentBench reads over immutable R4 captures.

Only the documented search subset is implemented. The loopback URL identifies
a local cursor in a trace. No network requests or live chart fallbacks occur.
"""

import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

from .fhir_access import FhirAccess, InfrastructureError, ToolInputError

BASE = "http://127.0.0.1:0/frozen"


def _date_filter(value):
    match = re.fullmatch(r"(eq|ge|gt|le|lt)?(\d{4}-\d\d-\d\d(?:T.+)?)", value)
    try:
        if not match:
            raise ValueError
        op, text = match.groups()
        start = datetime.fromisoformat(text)
        if len(text) == 10:
            start = start.replace(tzinfo=UTC)
            end = start + timedelta(days=1)
        else:
            if start.utcoffset() is None:
                raise ValueError
            end = start + timedelta(microseconds=1)
    except (ValueError, OverflowError):
        raise ToolInputError(
            "Use a UTC calendar date or offset timestamp and eq/ge/gt/le/lt"
        ) from None

    def matches(record):
        raw = record.get("effectiveDateTime")
        if not raw:
            if (
                "effectivePeriod" in record
                or "effectiveInstant" in record
                or "effectiveTiming" in record
            ):
                raise ToolInputError("Snapshot date filter requires effectiveDateTime")
            return False
        try:
            stamp = datetime.fromisoformat(raw)
            if stamp.utcoffset() is None:
                raise ValueError
        except (ValueError, TypeError):
            raise ToolInputError(
                "Cannot filter an ambiguous observation time"
            ) from None
        return {
            "eq": start <= stamp < end,
            "ge": stamp >= start,
            "gt": stamp >= end,
            "le": stamp < end,
            "lt": stamp < start,
        }[op or "eq"]

    return matches


def _token(concepts, value):
    system, sep, code = value.rpartition("|")
    return any(
        c.get("code") == code and (not sep or c.get("system", "") == system)
        for concept in concepts
        for c in concept.get("coding", [])
    )


def _search(records, params):
    if any(not value or "," in value for value in params.values()):
        raise ToolInputError("Use a single non-empty value per snapshot filter")
    for key in ("code", "category"):
        value = params.get(key, "")
        if value.count("|") > 1 or value.endswith("|"):
            raise ToolInputError("Use code or system|code")
    date = _date_filter(params["date"]) if "date" in params else None
    for record in records:
        if "_id" in params and record["id"] != params["_id"]:
            continue
        if "status" in params and record.get("status") != params["status"]:
            continue
        concept = record.get("code", {})
        if "code" in params and not _token([concept], params["code"]):
            continue
        if "category" in params and not _token(
            record.get("category", []), params["category"]
        ):
            continue
        if "code:text" in params:
            labels = [
                concept.get("text", ""),
                *(c.get("display", "") for c in concept.get("coding", [])),
            ]
            if not any(
                label.casefold().startswith(params["code:text"].casefold())
                for label in labels
            ):
                continue
        if date is None or date(record):
            yield record


def frozen_access(bundle, *, snapshot_info=None, chart_only=True):
    """Use standard gateway scope checks before the private snapshot transport."""
    cursors = {}
    pages = {}

    def transport(url, *, timeout):
        path, _, query = url.removeprefix(BASE + "/").partition("?")
        if path in expected:
            return 200, deepcopy(expected[path])
        if path not in ("Observation", "Patient"):
            raise ToolInputError(
                "Frozen charts support Patient and Observation reads and searches only"
            )
        if url in cursors:
            key, offset = cursors[url]
        else:
            key, offset = url, 0
            if key not in pages:
                params = dict(parse_qsl(query, keep_blank_values=True))
                limit = int(params.pop("_count"))
                # FhirAccess checked patient scope before dispatch. Every observation
                # was independently checked against this patient at binding time.
                matches = list(_search(by_kind[path], params))
                pages[key] = (matches, limit, len(pages))
        matches, limit, index = pages[key]
        end = offset + limit
        body = {
            "resourceType": "Bundle",
            "type": "searchset",
            "total": len(matches),
            "entry": [{"resource": deepcopy(r)} for r in matches[offset:end]],
        }
        if end < len(matches):
            target = f"{BASE}/{path}?page={index}-{end}"
            cursors[target] = (key, end)
            body["link"] = [{"relation": "next", "url": target}]
        return 200, body

    access = FhirAccess(bundle, BASE, transport, snapshot_info, chart_only=chart_only)
    expected = access.expected
    by_kind = {"Patient": [], "Observation": []}
    for record in access.expected.values():
        kind = record["resourceType"]
        if kind not in by_kind or (
            kind == "Observation"
            and record.get("subject", {}).get("reference") != access.patient_ref
        ):
            raise InfrastructureError(
                "Expected only the selected benchmark patient and their observations"
            )
        by_kind[kind].append(record)
    return access
