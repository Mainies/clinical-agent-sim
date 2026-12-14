import unittest
from unittest.mock import patch

from clinical_sim import au_capabilities as audit


def obligation(level):
    return {"url": audit.EXT + "expectation", "valueCode": level}


def statement():
    return {
        "rest": [
            {
                "resource": [
                    {
                        "type": "Patient",
                        "extension": [
                            obligation("SHALL"),
                            {
                                "url": audit.EXT + "search-parameter-combination",
                                "extension": [
                                    obligation("SHOULD"),
                                    {"url": "required", "valueString": "name"},
                                ],
                            },
                        ],
                        "interaction": [
                            {"code": "read", "extension": [obligation("SHALL")]}
                        ],
                        "searchParam": [
                            {"name": "identifier", "extension": [obligation("SHALL")]}
                        ],
                    }
                ]
            }
        ]
    }


def metadata():
    return {
        "resourceType": "CapabilityStatement",
        "fhirVersion": "4.0.1",
        "rest": [
            {
                "mode": "server",
                "resource": [
                    {"type": "Patient", "searchParam": [{"name": "identifier"}]}
                ],
            }
        ],
    }


class CapabilityTests(unittest.TestCase):
    def test_version_and_absent_resources_are_explicit(self):
        data = metadata()
        data["instantiates"] = ["guide|1", "guide", "guide|2.0.0", "other"]
        self.assertEqual(
            [d["status"] for d in audit.declarations(data, "guide")],
            ["other version", "unversioned", "exact"],
        )
        data["rest"][0]["resource"] = []
        self.assertEqual(
            audit.compare("responder", statement(), data)[0]["access"], "absent"
        )

    def test_server_declaration_does_not_grant_model_search(self):
        requester = audit.compare("requester", statement(), metadata())[0]
        responder = audit.compare("responder", statement(), metadata())[0]
        self.assertEqual(requester["scope_filter"], "_id")
        self.assertEqual(requester["missing_shall_search_names"], ["identifier"])
        self.assertEqual(responder["missing_shall_search_names"], [])
        self.assertEqual(responder["missing_shall_interactions"], ["read"])
        self.assertEqual(
            requester["combinations_to_test"][0]["missing_names"], ["name"]
        )

    @patch.object(audit, "get_json")
    def test_nonempty_response_is_flagged_without_copying_records(self, get):
        get.side_effect = [
            (200, metadata()),
            (
                200,
                {
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [{"resource": {"id": "private-fixture"}}],
                },
            ),
        ]
        _, probes = audit.read_server("http://localhost:8088/fhir", statement())
        self.assertFalse(probes[0]["returned_empty_searchset"])
        self.assertNotIn("private-fixture", str(probes))

    @patch.object(audit, "get_json")
    def test_probe_rejects_remote_base(self, get):
        with self.assertRaises(ValueError):
            audit.read_server("http://example.org/fhir", statement())
        get.assert_not_called()
