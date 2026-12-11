"""Exercise the isolated MedAgentBench export with synthetic search responses."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from clinical_sim import mab2_au_export as export

BASE = "http://127.0.0.1:8080/fhir/"
PATIENT = {"resourceType": "Patient", "id": "p", "identifier": [{"value": "p"}]}


def observation(identity):
    return {
        "resourceType": "Observation",
        "id": identity,
        "subject": {"reference": "Patient/p"},
        "meta": {"lastUpdated": "2020-06-01T00:00:00Z", "versionId": "7"},
        "code": {"coding": [{"system": "urn:local", "code": "SYNTH"}]},
        "valueQuantity": {"value": 1.25, "unit": "mg"},
    }


def page(*resources, following=None, total=None):
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(resources) if total is None else total,
        "entry": [
            {
                "resource": item,
                "fullUrl": "http://server.invalid/private",
                "search": {"mode": "match"},
            }
            for item in resources
        ],
        "link": [] if following is None else [{"relation": "next", "url": following}],
    }


class ExportTests(unittest.TestCase):
    def test_real_http_get_only_opaque_paging_and_no_redirects(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append(self.path)
                path = urlsplit(self.path).path
                if path == "/fhir/Patient":
                    result = page(PATIENT)
                elif path == "/fhir/Observation":
                    result = page(
                        observation("b"),
                        total=2,
                        following="/fhir?_getpages=x%2By&_getpagesoffset=1",
                    )
                elif path == "/fhir":
                    result = page(observation("a"), total=2)
                elif path == "/fhir/Condition":
                    result = page()
                else:
                    self.send_response(302)
                    self.send_header("Location", "/fhir/Patient")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/fhir+json")
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://localhost:{server.server_port}/fhir"
                bundle = export.export_patient(
                    base, "p", ["Observation", "Patient", "Condition"]
                )
                self.assertEqual(
                    bundle,
                    {
                        "resourceType": "Bundle",
                        "type": "collection",
                        "entry": [
                            {"resource": r}
                            for r in (PATIENT, observation("a"), observation("b"))
                        ],
                    },
                )
                self.assertEqual(
                    parse_qs(urlsplit(requests[0]).query)["identifier"], ["p"]
                )
                self.assertEqual(
                    parse_qs(urlsplit(requests[2]).query)["patient"], ["p"]
                )
                self.assertEqual(requests[3], "/fhir?_getpages=x%2By&_getpagesoffset=1")
                with self.assertRaisesRegex(RuntimeError, "302"):
                    export.export_patient(base, "p", ["Procedure"])
                self.assertEqual(urlsplit(requests[-1]).path, "/fhir/Procedure")
            finally:
                server.shutdown()
                thread.join()

    def test_destination_and_resource_scope_checked_before_connection(self):
        with patch.object(export, "_get") as get:
            for base in (
                "https://server.invalid/fhir",
                "http://127.0.0.1:8088/fhir",
                BASE + "?target=another",
                "http://private@localhost:8080/fhir",
            ):
                with self.subTest(base=base), self.assertRaises(ValueError):
                    export.export_patient(base, "p", [])
            with self.assertRaises(ValueError):
                export.export_patient(BASE, "a,b", [])
            with self.assertRaises(ValueError):
                export.export_patient(BASE, "p", ["Binary"])
            get.assert_not_called()

    def test_unsafe_continuations_are_never_requested(self):
        for link in (
            "http://server.invalid/fhir?_getpages=x",
            "//localhost:9999/fhir?_getpages=x",
            "/fhir/Patient?identifier=p",
            "/fhir/Observation?patient=other",
            "/fhir/$export?_getpages=x",
            "/fhir/Observation?_count=10",
        ):
            pages = [page(PATIENT), page(observation("a"), total=2, following=link)]
            with (
                self.subTest(link=link),
                patch.object(export, "_get", side_effect=pages) as get,
            ):
                with self.assertRaises(RuntimeError):
                    export.export_patient(BASE, "p", ["Observation"])
                self.assertEqual(get.call_count, 2)

    def test_reject_unverified_scope_and_incomplete_searches(self):
        a = observation("a")
        b = observation("b")
        cursor = "?patient=p&page=2"
        more = page(a, total=2, following=cursor)
        missing_total = page(a)
        del missing_total["total"]
        for label, pages in {
            "absent patient": [page()],
            "wrong patient ID": [page(dict(PATIENT, id="other"))],
            "wrong identifier": [page(dict(PATIENT, identifier=[{"value": "other"}]))],
            "ambiguous identity": [page(PATIENT, PATIENT)],
            "foreign subject": [
                page(PATIENT),
                page(dict(a, subject={"reference": "Patient/other"})),
            ],
            "missing subject": [page(PATIENT), page(dict(a, subject={}))],
            "foreign nested reference": [
                page(PATIENT),
                page(dict(a, performer=[{"reference": "Patient/other"}])),
            ],
            "partial data": [
                page(PATIENT),
                page(dict(a, meta={"tag": [{"code": "SUBSETTED"}]})),
            ],
            "unknown total": [page(PATIENT), missing_total],
            "early end": [page(PATIENT), page(a, total=2)],
            "duplicate": [page(PATIENT), more, page(a, total=2)],
            "total changed": [page(PATIENT), more, page(b, total=1)],
            "wrong type": [page(PATIENT), page(dict(a, resourceType="Procedure"))],
            "ambiguous next": [page(PATIENT), dict(more, link=more["link"] * 2)],
            "cycle": [
                page(PATIENT),
                dict(more, total=3),
                page(b, total=3, following=cursor),
            ],
            "unexpected outcome": [
                page(PATIENT),
                page({"resourceType": "OperationOutcome"}),
            ],
        }.items():
            with (
                self.subTest(case=label),
                patch.object(export, "_get", side_effect=pages),
                self.assertRaises(RuntimeError),
            ):
                export.export_patient(BASE, "p", ["Observation"])
