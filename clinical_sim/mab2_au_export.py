"""Copy a read-only MedAgentBench v2 chart slice from an isolated local HAPI server.

Use a quiescent benchmark database. Searches across types are not transactional.
We retain the parsed resources, including source meta.lastUpdated used by graders.
Server-generated search envelopes, page URLs and operation messages stay out of
the collection. This is a private source snapshot, not a de-identified publication
or a claim of AU Core conformance. Only the pinned benchmark's literal patient
references are supported. The exporter never dereferences resource links.
"""

import http.client
import json
import re
from collections.abc import Iterable
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

# Readable patient-bound resource types in the pinned v2 tool set.
SEARCH_TYPES = frozenset({"Observation", "Condition", "MedicationRequest", "Procedure"})
_BASE = re.compile(r"http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/fhir/?")
_ID = re.compile(r"[A-Za-z0-9.-]{1,64}")


def _id(value):
    return isinstance(value, str) and value not in {".", ".."} and _ID.fullmatch(value)


def _get(port, target, timeout):
    # Connect directly, without environment proxies, cookies or automatic redirects.
    # Continuation URLs can change only the request target, never the socket peer.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", target, headers={"Accept": "application/fhir+json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Benchmark search returned HTTP {response.status}")
        return json.loads(response.read())
    except (http.client.HTTPException, OSError, ValueError) as exc:
        raise RuntimeError(f"Benchmark search failed ({type(exc).__name__})") from None
    finally:
        conn.close()


def _continuation(port, previous, url, kind, mrn):
    if not isinstance(url, str) or not url or "#" in url:
        raise RuntimeError("Malformed benchmark continuation")
    parts = urlsplit(urljoin(f"http://127.0.0.1:{port}{previous}", url))
    if (
        parts.scheme != "http"
        or parts.netloc not in {f"127.0.0.1:{port}", f"localhost:{port}"}
        or parts.path not in {"/fhir", "/fhir/", f"/fhir/{kind}"}
    ):
        raise RuntimeError("Benchmark continuation left the original search endpoint")
    # HAPI may use an opaque server-side search handle instead of repeating
    # patient parameters. Still check every returned resource independently.
    params = parse_qs(parts.query, keep_blank_values=True)
    key = "identifier" if kind == "Patient" else "patient"
    allowed = {mrn} if kind == "Patient" else {mrn, f"Patient/{mrn}"}
    if key in params:
        if len(params[key]) != 1 or params[key][0] not in allowed:
            raise RuntimeError("Benchmark continuation changed the patient filter")
    elif not any(params.get("_getpages", [])):
        raise RuntimeError("Benchmark continuation lacks patient filter or HAPI handle")
    return parts.path + "?" + parts.query


def _check_patient_references(value, patient, *, root=False):
    """Reject a second patient even in a nested reference or contained resource."""
    if isinstance(value, list):
        for item in value:
            _check_patient_references(item, patient)
    elif isinstance(value, dict):
        if not root and value.get("resourceType") == "Patient":
            raise RuntimeError("Nested patient in benchmark record")
        ref = value.get("reference")
        if (
            isinstance(ref, str)
            and re.search(r"(?:^|/)Patient/", ref)
            and ref != patient
        ):
            raise RuntimeError("Unexpected patient reference in benchmark record")
        for item in value.values():
            _check_patient_references(item, patient)


def _check_resource(resource, kind, mrn):
    if resource.get("resourceType") != kind or not _id(resource.get("id")):
        raise RuntimeError("Unexpected benchmark resource type or missing ID")
    if any(
        tag.get("code") == "SUBSETTED"
        for tag in resource.get("meta", {}).get("tag", [])
    ):
        raise RuntimeError("Benchmark returned a partial resource")
    patient = f"Patient/{mrn}"
    if kind == "Patient":
        if resource["id"] != mrn or not any(
            identifier.get("value") == mrn
            for identifier in resource.get("identifier", [])
        ):
            raise RuntimeError("Patient ID and identifier must match the benchmark MRN")
    elif resource.get("subject", {}).get("reference") != patient:
        raise RuntimeError("Missing or mismatched benchmark subject")
    _check_patient_references(resource, patient, root=True)


def _search(port, kind, mrn, timeout):
    key = "identifier" if kind == "Patient" else "patient"
    query = urlencode({key: mrn, "_count": 100, "_total": "accurate"})
    target = f"/fhir/{kind}?{query}"
    seen = set()
    resources = {}
    total = None
    while target:
        if target in seen:
            raise RuntimeError("Repeated benchmark continuation")
        seen.add(target)
        page = _get(port, target, timeout)
        if page.get("resourceType") != "Bundle" or page.get("type") != "searchset":
            raise RuntimeError("Expected a benchmark search set")
        if "total" in page:
            count = page["total"]
            if (
                type(count) is not int
                or count < 0
                or (total is not None and total != count)
            ):
                raise RuntimeError("Invalid or inconsistent benchmark total")
            total = count
        entries = page.get("entry", [])
        links = page.get("link", [])
        if not isinstance(entries, list) or not isinstance(links, list):
            raise TypeError("Malformed benchmark search set")
        for entry in entries:
            if entry.get("search", {}).get("mode", "match") != "match":
                raise RuntimeError("Unexpected included resource or search outcome")
            resource = entry["resource"]
            _check_resource(resource, kind, mrn)
            if resource["id"] in resources:
                raise RuntimeError("Duplicate benchmark resource")
            resources[resource["id"]] = resource
        following = [link["url"] for link in links if link["relation"] == "next"]
        if not following:
            break
        if (
            len(following) != 1
            or not entries
            or (total is not None and len(resources) >= total)
        ):
            raise RuntimeError("Ambiguous or inconsistent benchmark pagination")
        target = _continuation(port, target, following[0], kind, mrn)
    if total is None or len(resources) != total:
        raise RuntimeError("Incomplete benchmark search or missing total")
    if kind == "Patient" and total != 1:
        raise RuntimeError("Expected one benchmark patient")
    return [resources[key] for key in sorted(resources)]


def export_patient(
    base: str, mrn: str, resource_types: Iterable[str], *, timeout: float = 30
) -> dict:
    """Return a deterministic collection Bundle or fail without publishing a partial chart.

    Patient is always included. Use http://127.0.0.1:8080/fhir on the isolated
    benchmark host. A missing total, ambiguous identity, unsupported continuation
    or malformed search is an infrastructure problem, never an empty finding.
    """
    match = _BASE.fullmatch(base)
    if not match or not 1 <= (port := int(match[1])) <= 65535 or port == 8088:
        raise ValueError(
            "Use the isolated benchmark loopback /fhir endpoint with explicit port"
        )
    if not _id(mrn):
        raise ValueError("Expected a benchmark MRN usable as a FHIR ID")
    requested = set(resource_types) - {"Patient"}
    if not requested <= SEARCH_TYPES:
        raise ValueError("Unsupported benchmark resource type")
    entries = []
    try:
        for kind in ["Patient", *sorted(requested)]:
            for resource in _search(port, kind, mrn, timeout):
                entries.append({"resource": resource})
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Malformed benchmark response ({type(exc).__name__})"
        ) from None
    return {"resourceType": "Bundle", "type": "collection", "entry": entries}
