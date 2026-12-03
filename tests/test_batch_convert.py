import json
from pathlib import Path
import tempfile
import unittest

from clinical_sim.batch_convert import convert_collection
from test_conversion import fixture


class BatchConversionTests(unittest.TestCase):
    def test_collection_membership_isolation_and_source_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            originals = {}
            for i in range(2):
                raw = fixture()
                raw["case_id"] = f"PRIVATE_CASE_{i}"
                path = source / f"{i}.json"
                path.write_text(json.dumps(raw))
                originals[path] = path.read_bytes()
            output = Path(tmp) / "v1"
            result = convert_collection(source, output, 2)
            self.assertEqual(result["case_count"], 2)
            manifest = json.loads((output / "manifest.json").read_text())
            self.assertEqual(manifest["purpose"], "development_evaluation")
            self.assertEqual(len({c["patient_reference"] for c in manifest["cases"]}), 2)
            for case in manifest["cases"]:
                self.assertNotIn("PRIVATE_", (output / case["directory"] / "bundle.json").read_text())
            self.assertTrue(all(p.read_bytes() == data for p, data in originals.items()))
            with self.assertRaises(ValueError):
                convert_collection(source, output, 2)

    def test_preflight_failure_does_not_publish_partial_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            for i in range(2):
                (source / f"{i}.json").write_text(json.dumps(fixture()))
            output = Path(tmp) / "v1"
            with self.assertRaises(ValueError):
                convert_collection(source, output, 2)  # duplicate identity
            self.assertFalse(output.exists())
            with self.assertRaises(ValueError):
                convert_collection(source, output, 3)
            self.assertFalse(output.exists())
