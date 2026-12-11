"""Synthetic checks for AU Core profile routing and audit completeness."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from clinical_sim.navigation import OBSERVATION_CATEGORY
from scripts import validate_au_core as audit


class ProfileAuditTests(unittest.TestCase):
    def test_select_only_supported_candidates(self):
        self.assertEqual(audit.target({"resourceType": "Patient"}), "patient")
        self.assertIsNone(audit.target({"resourceType": "MedicationAdministration"}))
        coding = {"system": "local", "code": "8867-4"}
        observation = {"resourceType": "Observation", "code": {"coding": [coding]}}
        self.assertIsNone(audit.target(observation))
        coding["system"] = "http://loinc.org"
        self.assertEqual(audit.target(observation), "heartrate")
        observation["category"] = [
            {"coding": [{"system": OBSERVATION_CATEGORY, "code": "laboratory"}]}
        ]
        self.assertIsNone(audit.target(observation))
        del observation["code"]
        self.assertEqual(audit.target(observation), "diagnosticresult-path")

    def test_incomplete_results_cannot_generate_a_summary(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "jobs.jsonl").write_text("{}\n")
            (root / "outcomes.jsonl").write_text("")
            with self.assertRaises(ValueError):
                audit.summarise(root)

    @unittest.skipUnless(
        os.getenv("RUN_AU_CORE_VALIDATOR") == "1", "requires local AU packages and HAPI"
    )
    def test_explicit_profile_detects_missing_patient_identifier(self):
        patient = {
            "resourceType": "Patient",
            "id": "example",
            "name": [{"family": "Example", "given": ["Alex"]}],
            "gender": "unknown",
            "birthDate": "1990-01-01",
            "identifier": [{"system": "https://example.org/id", "value": "123"}],
        }
        missing = {**patient, "id": "missing"}
        del missing["identifier"]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "bundle.json"
            path.write_text(
                json.dumps(
                    {
                        "resourceType": "Bundle",
                        "type": "collection",
                        "entry": [{"resource": patient}, {"resource": missing}],
                    }
                )
            )
            pin = audit.digest(path)
            cohort = root / "cohort.json"
            cohort.write_text(
                json.dumps({"cases": [{"bundle": path.name, "bundle_sha256": pin}]})
            )
            output = root / "report"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.validate_au_core",
                    "--cohort",
                    str(cohort),
                    "--out",
                    str(output),
                ],
                check=True,
                cwd=audit.ROOT,
            )
            summary = json.loads((output / "summary.json").read_text())
            self.assertEqual(summary["profiles"][0]["with_errors"], 1)
            self.assertTrue(
                any(i["field"] == "Patient.identifier" for i in summary["issue_counts"])
            )
            self.assertNotIn("Alex", json.dumps(summary))
            self.assertEqual(audit.digest(path), pin)
