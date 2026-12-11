"""Exercise the human and candidate read paths on one deliberately paged chart."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clinical_sim.fhir_access import ToolInputError
from clinical_sim.mab2_au import build
from clinical_sim.mab2_chart import frozen_access
from clinical_sim.mab2_retrieval import check, probe


def fixture():
    records = [{"resourceType": "Patient", "id": "p", "birthDate": "1970-01-01"}]
    for i in range(11):
        records.append(
            {
                "resourceType": "Observation",
                "id": str(i),
                "subject": {"reference": "Patient/p"},
                "status": "final",
                "code": {
                    "text": "Glucose",
                    "coding": [{"system": "urn:test", "code": "GLU"}],
                },
                "category": [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                "code": "laboratory",
                            }
                        ]
                    }
                ],
                "effectiveDateTime": f"2023-11-13T{i:02}:00:00+10:00",
                "valueQuantity": {"value": i + 100, "unit": "mg/dL"},
            }
        )
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"resource": r} for r in records],
    }


class FrozenChartTest(unittest.TestCase):
    def test_filters_scope_and_rendered_paging(self):
        access = frozen_access(fixture())

        def search(**params):
            return access.execute(
                "fhir_search",
                {"resource_type": "Observation", "params": {"patient": "p", **params}},
            )["fhir"]

        self.assertEqual(search(code="urn:other|GLU")["total"], 0)
        self.assertEqual(search(code="urn:test|GLU", date="ge2023-11-13")["total"], 1)
        self.assertEqual(
            search(**{"code:text": "glu", "category": "laboratory", "status": "final"})[
                "total"
            ],
            11,
        )
        for params in ({"patient": "other"}, {"date": "2023"}, {"code": "GLU,MG"}):
            with self.assertRaises(ToolInputError):
                search(**params)
        with self.assertRaises(ToolInputError):
            access.execute("fhir_next_page", {"url": "http://localhost/fhir"})
        result = probe(access, ("original", "task7"), {"id": "task7_1"}, [110])
        self.assertEqual(result["pages"], 3)
        with (
            patch(
                "clinical_sim.mab2_retrieval.ObservationRenderer.render",
                return_value="missing",
            ),
            self.assertRaisesRegex(ValueError, "rendered evidence"),
        ):
            probe(access, ("original", "task7"), {"id": "task7_1"}, [110])

    @unittest.skipUnless(
        importlib.util.find_spec("langgraph"), "Viewer dependencies required"
    )
    def test_viewer_and_retrieval_share_scoped_publication(self):
        from clinical_sim.app import Workspace

        task = {
            "id": "task7_1",
            "mrn": "p",
            "mode": "read_only",
            "label": "Latest",
            "instruction": "Latest?",
            "context": "",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("clinical_sim.mab2_au.export_patient", return_value=fixture()),
        ):
            root = Path(tmp)
            build([("original", task)], "unused", root / "run", 1, "fixture")
            report = check(root / "run", root / "report")
            self.assertIn("| adapted | 1 | 0 | 0 | 3 |", report.read_text())
            workspace = Workspace(
                cohort=root / "run/adapted/cohort.json", frozen_mab2=True
            )
            self.assertTrue(workspace.status()["chart_only"])
            access = workspace.access()
            chart = access.chart()
            self.assertEqual(len(chart["resources"]), 12)
            row = access.execute("chart_review", {"view": "lab_trends", "limit": 1})[
                "view"
            ]["rows"][0]
            self.assertEqual(row["ref"], "Observation/10")
            catalog = root / "run/original/cohort.json"
            catalog.write_text(json.dumps({}))
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                check(root / "run", root / "tampered")
