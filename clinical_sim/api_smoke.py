"""Import a converted pilot into a loopback FHIR server and verify real API reads.

Writes are explicit setup, not candidate tools. Saves private HTTP traces without
printing clinical data. Refuses remote hosts and cross-origin pagination links.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .convert import check_fidelity, write_json


def field_matches(key, expected, actual):
    """FHIR servers may reserialize equivalent XHTML entity encodings."""
    if key != "text" or not isinstance(actual, dict):
        return expected == actual
    if {k: v for k, v in expected.items() if k != "div"} != {k: v for k, v in actual.items() if k != "div"}:
        return False
    return ET.canonicalize(expected["div"]) == ET.canonicalize(actual.get("div", ""))


class Client:
    def __init__(self, base, trace_dir):
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1") or parsed.username:
            raise ValueError("Pilot imports are restricted to a loopback HTTP server")
        self.base = base.rstrip("/")
        self.trace_dir = trace_dir
        trace_dir.mkdir(parents=True, exist_ok=False)
        self.sequence = 0

    def request(self, method, path, body=None, expected=200, headers=None):
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        base_parts, parts = urllib.parse.urlsplit(self.base), urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc) != (base_parts.scheme, base_parts.netloc):
            raise ValueError("Cross-origin pagination rejected")
        if not (parts.path == base_parts.path or parts.path.startswith(base_parts.path + "/")):
            raise ValueError("Request outside FHIR base rejected")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
            headers={"Accept": "application/fhir+json", "Content-Type": "application/fhir+json", **(headers or {})})
        # Do not follow redirects carrying case data outside the loopback server.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            response = urllib.request.build_opener(NoRedirect).open(req, timeout=90)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status = response.status
            raw = response.read().decode()
            response_headers = dict(response.headers)
        self.sequence += 1
        write_json(self.trace_dir / f"{self.sequence:03d}.json", {
            "method": method, "url": url, "request": body,
            "request_headers": dict(req.header_items()), "status": status,
            "response_headers": response_headers, "response_body": raw})
        if status != expected:
            raise RuntimeError(f"Expected HTTP {expected}, got {status}; see trace {self.sequence}")
        return json.loads(raw)


def run(base, case_dir, output, import_bundle=False):
    case_dir, output = Path(case_dir), Path(output)
    client = Client(base, output / "http")
    manifest = json.loads((case_dir / "manifest.json").read_text())
    bundle_bytes = (case_dir / "bundle.json").read_bytes()
    if hashlib.sha256(bundle_bytes).hexdigest() != manifest["bundle_sha256"]:
        raise ValueError("Converted bundle no longer matches its manifest")
    bundle = json.loads(bundle_bytes)
    patient_ref = manifest["patient_reference"]
    capability = client.request("GET", "metadata")
    assert capability["resourceType"] == "CapabilityStatement"
    assert capability["fhirVersion"] == "4.0.1"
    expected_resources = {e["request"]["url"]: e["resource"] for e in bundle["entry"]}
    if import_bundle:
        # Isolate this pilot from previously loaded patients.
        patients = client.request("GET", "Patient?_count=2")
        existing = {f"Patient/{e['resource']['id']}" for e in patients.get("entry", [])
                    if e.get("resource", {}).get("resourceType") == "Patient"}
        if existing - {patient_ref} or patients.get("total", len(existing)) > len(existing):
            raise ValueError("Server contains other patients; use an isolated pilot database")
        transaction = client.request("POST", "", bundle)
        assert transaction["type"] == "transaction-response"
        assert len(transaction["entry"]) == len(expected_resources)
        assert all(e["response"]["status"].split()[0] in ("200", "201") for e in transaction["entry"])

    read_resources = {}
    for relative, expected in expected_resources.items():
        resource = client.request("GET", relative)
        # Server IDs/meta are allowed; all submitted evidence fields must survive.
        for key, value in expected.items():
            if not field_matches(key, value, resource.get(key)):
                raise AssertionError(f"Roundtrip mismatch at {relative}.{key}")
        read_resources[relative] = resource

    pages_by_type = {}
    for resource_type in ("Observation", "DocumentReference", "DiagnosticReport"):
        query = urllib.parse.urlencode({"patient": patient_ref, "_count": 5})
        next_url = f"{resource_type}?{query}"
        found, seen_links, pages = set(), set(), 0
        while next_url:
            if next_url in seen_links or pages >= 100:
                raise AssertionError("Invalid pagination loop")
            seen_links.add(next_url)
            result = client.request("GET", next_url)
            assert result["resourceType"] == "Bundle" and result["type"] == "searchset"
            for entry in result.get("entry", []):
                resource = entry["resource"]
                if resource["resourceType"] != resource_type:
                    continue
                assert resource["subject"]["reference"] == patient_ref
                relative = f"{resource_type}/{resource['id']}"
                if relative in found:
                    raise AssertionError("Duplicate search match across pages")
                found.add(relative)
            pages += 1
            next_url = next((link["url"] for link in result.get("link", []) if link["relation"] == "next"), None)
        assert found == {key for key in expected_resources if key.startswith(resource_type + "/")}
        pages_by_type[resource_type] = pages

    empty = client.request("GET", "Observation?patient=Patient/nonexistent-pilot-patient")
    assert not empty.get("entry")
    missing = client.request("GET", "Patient/nonexistent-pilot-patient", expected=404)
    assert missing["resourceType"] == "OperationOutcome"
    invalid = client.request("GET", "Observation?unsupported_pilot_parameter=true",
                             expected=400, headers={"Prefer": "handling=strict"})
    assert invalid["resourceType"] == "OperationOutcome"
    patient = json.loads((case_dir / "private" / "patient-projection.json").read_text())
    fetched_bundle = {"entry": [{"resource": read_resources[e["request"]["url"]]} for e in bundle["entry"]]}
    fidelity = check_fidelity(fetched_bundle, patient)
    report = {"status": "passed", "base_url": base, "patient_reference": patient_ref,
              "fhir_version": capability["fhirVersion"], "server_software": capability.get("software"),
              "resource_counts": dict(Counter(r["resourceType"] for r in read_resources.values())),
              "search_pages": pages_by_type, "http_calls": client.sequence,
              "all_resource_reads_match": True, "empty_search": True, "missing_read_404": True,
              "invalid_search_400": True, "fidelity": fidelity,
              "scope": "Local server/API pilot; no candidate model or clinical grading executed"}
    write_json(output / "report.json", report)
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--base", default="http://127.0.0.1:8088/fhir")
    parser.add_argument("--import-bundle", action="store_true")
    args = parser.parse_args()
    run(args.base, args.case_dir, args.output, args.import_bundle)


if __name__ == "__main__":
    main()
