"""Exercise the paired pipeline without any benchmark files or server."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from clinical_sim import mab2_au as pilot
from clinical_sim.mab2_au_mapping import UCUM, adapt
from clinical_sim.snapshot import read_publication


def bundle():
    resources = [
        {"resourceType": "Patient", "id": "p", "birthDate": "1970-01-01"},
        {
            "resourceType": "Observation",
            "id": "o",
            "subject": {"reference": "Patient/p"},
            "code": {"coding": [{"system": "urn:local", "code": "GLU"}]},
            "effectiveDateTime": "2023-11-13T09:00:00Z",
            "valueQuantity": {"value": 100, "unit": "mg/dL"},
        },
    ]
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"resource": r} for r in resources],
    }


def task(number, mode="read_only", index=0):
    return {
        "id": f"task{number}_{index}",
        "instruction": "Original question",
        "context": "Original context",
        "label": "Fixture",
        "mode": mode,
        "mrn": "p",
        "sol": "PRIVATE_ANSWER",
    }


class AustralianPilot(unittest.TestCase):
    def test_additive_idempotent_units_and_conflicts(self):
        raw = bundle()
        copy = deepcopy(raw)
        derived, ledger = adapt(raw)
        self.assertEqual(copy, raw)
        self.assertEqual(pilot.records(derived)[1]["valueQuantity"]["system"], UCUM)
        self.assertTrue(ledger)
        self.assertEqual(adapt(derived), (derived, []))
        for quantity in (
            {"unit": "mg/dl"},
            {"unit": "mg/dL", "code": "local"},
            {"unit": "mg/dL", "system": "urn:other"},
        ):
            pilot.records(raw)[1]["valueQuantity"] = quantity
            self.assertEqual(adapt(raw), (raw, []))

    def test_reference_change_and_sentinel_are_distinct(self):
        source = bundle()
        changed = deepcopy(source)
        pilot.records(changed)[1]["valueQuantity"]["value"] = 10
        self.assertEqual(
            pilot.compare("original", task(7), source, changed), "reference_changed"
        )
        self.assertEqual(
            pilot.compare("original", task(4), source, changed), "matched_sentinel"
        )

    def test_deduplicates_charts_preserves_prompt_and_exclusions(self):
        tasks = [
            ("original", t)
            for t in (task(2), task(7), task(7, index=1), task(3, "simulated_write"))
        ]
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(pilot, "export_patient", return_value=bundle()) as get,
        ):
            out = Path(temp) / "run"
            result = pilot.build(tasks, "unused", out, 1, "fixture")
            get.assert_called_once()
            self.assertEqual(
                result["status"],
                {"matched_value": 2, "outside_sample": 1, "excluded": 1},
            )
            questions = json.loads((out / "question-inventory.json").read_bytes())
            self.assertEqual(len(questions), 2)
            self.assertEqual(questions[0]["instruction"], "Original question")
            self.assertNotIn("PRIVATE_ANSWER", str(questions))
            self.assertNotIn("mrn", questions[0])
            for arm in ("original", "adapted"):
                directory = out / arm
                (entry,) = json.loads((directory / "cohort.json").read_bytes())["cases"]
                chart, _, _, restricted = read_publication(
                    directory / entry["bundle"], entry=entry
                )
                self.assertTrue(restricted)
                self.assertNotIn("PRIVATE_ANSWER", str(chart))
            with self.assertRaises(FileExistsError):
                pilot.build(tasks, "unused", out, 1, "fixture")

    def test_frozen_replay_checks_integrity_and_never_queries_live_chart(self):
        tasks = [("original", task(2))]
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(pilot, "export_patient", return_value=bundle()) as fetch,
        ):
            root = Path(temp)
            original = pilot.build(tasks, "unused", root / "first", 30, "fixture")
            repeat = pilot.build(
                tasks, "unused", root / "second", None, "unused", replay=root / "first"
            )
            self.assertEqual(original["cohort_sha256"], repeat["cohort_sha256"])
            self.assertEqual(repeat["source_image_as_supplied"], "fixture")
            self.assertEqual(repeat["per_family"], 30)
            self.assertTrue(repeat["replayed_summary_sha256"])
            (root / "first/original/chart-001/bundle.json").write_text("{}")
            with self.assertRaises(ValueError):
                pilot.build(
                    tasks, "unused", root / "third", 1, "unused", replay=root / "first"
                )
            fetch.assert_called_once()

    def test_failure_stays_in_denominator(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(pilot, "export_patient", side_effect=RuntimeError("failed")),
        ):
            out = Path(temp) / "run"
            result = pilot.build([("original", task(2))], "unused", out, 1, "fixture")
            self.assertEqual(result["status"], {"extraction_failed": 1})
            self.assertEqual(result["cohort_sha256"], {})
            self.assertEqual(
                json.loads((out / "question-inventory.json").read_bytes()), []
            )


class BenchmarkCodingTest(unittest.TestCase):
    def test_exact_signature_changes_profile_without_changing_measurement(self):
        from clinical_sim.mab2_au_mapping import CATEGORY, LOCAL, LOINC
        from scripts.validate_au_core import target

        raw = bundle()
        obs = pilot.records(raw)[1]
        obs["code"] = {
            "text": "HEARTRATE",
            "coding": [{"system": LOINC, "code": "HEARTRATE", "display": "HEARTRATE"}],
        }
        obs["category"] = [
            {
                "coding": [
                    {"system": CATEGORY, "code": "laboratory", "display": "Laboratory"}
                ]
            }
        ]
        obs["valueQuantity"] = {
            "value": 72,
            "system": UCUM,
            "unit": "bpm",
            "code": "bpm",
        }
        mapped, changes = adapt(raw)
        revised = pilot.records(mapped)[1]
        self.assertEqual(target(obs), "diagnosticresult-path")
        self.assertEqual(target(revised), "heartrate")
        self.assertEqual(revised["code"]["coding"][0]["system"], LOCAL)
        self.assertEqual(
            revised["valueQuantity"], dict(obs["valueQuantity"], code="/min")
        )
        self.assertIn(
            {"system": "http://snomed.info/sct", "code": "364075005"},
            revised["code"]["coding"],
        )
        self.assertEqual(changes[0]["before"], LOINC)
        self.assertEqual(adapt(mapped), (mapped, []))
        obs["valueQuantity"]["code"] = "unknown"
        self.assertEqual([x["rule"] for x in adapt(raw)[1]], ["local_namespace"])
        obs["code"]["coding"][0]["system"] = "urn:other"
        self.assertEqual(adapt(raw), (raw, []))
