import copy
import json
from pathlib import Path
import tempfile
import unittest

from clinical_sim.convert import convert, make_bundle, project_patient, check_fidelity


def fixture():
    return {"case_id": "PRIVATE_CASE", "title": "PRIVATE_TITLE",
            "final_diagnosis": {"diagnosis": "PRIVATE_GOLD"},
            "chief_complaint": "Fever", "demographics": {"age": 42, "sex": "F"},
            "history": [{"category": "exposure", "content": "No recent travel.", "tags": ["PRIVATE_TAG"]}],
            "exam": [{"system": "general", "finding": "Alert."}],
            "labs": [{"name": "Example concentration", "value": 0, "unit": "mg/L", "reference_range": "0–5", "flag": None},
                     {"name": "Example assay", "value": "Not detected", "unit": None}],
            "imaging": [{"modality": "X-ray", "region": "chest", "description": "No focal opacity.", "interpretation": None}],
            "other_data": ["A diagnostic result already available in the full view."],
            "management": "PRIVATE_PLAN"}


class ConversionTests(unittest.TestCase):
    def test_gold_isolation_and_full_evidence(self):
        patient = project_patient(fixture())
        bundle, _, _ = make_bundle(patient)
        serialized = json.dumps(bundle)
        self.assertNotIn("PRIVATE_", serialized)
        self.assertIn("No recent travel.", serialized)
        self.assertIn("diagnostic result already available", serialized)
        resources = [e["resource"] for e in bundle["entry"]]
        observations = [r for r in resources if r["resourceType"] == "Observation" and r["code"]["coding"][0]["code"] == "labs"]
        self.assertEqual(observations[0]["valueQuantity"]["value"], 0)
        self.assertEqual(observations[1]["valueString"], "Not detected")
        self.assertTrue(all(r["status"] == "unknown" for r in observations))
        self.assertNotIn('"birthDate"', serialized)
        self.assertNotIn('"effectiveDateTime"', serialized)
        self.assertNotIn('"gender"', serialized)
        self.assertNotIn("age_unit", patient["demographics"])
        self.assertFalse(any(r["resourceType"] in ("DocumentReference", "Composition", "DiagnosticReport") for r in resources))
        self.assertTrue(check_fidelity(bundle, patient)["source_fields_exact"])

    def test_missing_is_not_negative_and_bad_value_rejected(self):
        raw = fixture()
        raw["labs"].append({"name": "Unreported", "value": None})
        patient = project_patient(raw)
        self.assertEqual(len(patient["labs"]), 3)
        patient["labs"][0]["value"] = {"unexpected": True}
        with self.assertRaises(ValueError):
            make_bundle(patient)

    def test_tampered_evidence_and_broken_reference_rejected(self):
        patient = project_patient(fixture())
        bundle, _, _ = make_bundle(patient)
        changed = copy.deepcopy(bundle)
        changed["entry"][1]["resource"]["valueString"] = "invented"
        with self.assertRaises(ValueError):
            check_fidelity(changed, patient)
        bundle["entry"][1]["resource"]["subject"]["reference"] = "Patient/missing"
        with self.assertRaises(ValueError):
            check_fidelity(bundle, patient)

    def test_source_preserved_and_output_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            original = json.dumps(fixture()).encode()
            source.write_bytes(original)
            output = Path(tmp) / "v1"
            result = convert(source, output)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(result["resource_counts"]["Observation"], 7)
            self.assertNotIn("PRIVATE_", (output / "bundle.json").read_text())
            with self.assertRaises(ValueError):
                convert(source, output)


if __name__ == "__main__":
    unittest.main()
