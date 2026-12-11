import json
import tempfile
import unittest
from pathlib import Path

from clinical_sim.mab2_au import publish, write
from scripts.mab2_au_report import comparison
from scripts.validate_au_core import digest, prepare, summarise


class PairedReport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        bundle = {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": [
                {"resource": {"resourceType": "Patient", "id": "private-name"}},
                {"resource": {"resourceType": "Observation", "id": "unknown"}},
            ],
        }
        pins = {}
        for arm in ("original", "adapted"):
            entry = publish(root, "chart-001", bundle, arm)
            cohort = root / arm / "cohort.json"
            pins[arm] = write(cohort, {"chart_only": True, "cases": [entry]})
            run = root / f"check-{arm}"
            run.mkdir()
            charts, _ = prepare(cohort, run)
            job = json.loads((run / "jobs.jsonl").read_text())
            outcomes = run / "outcomes.jsonl"
            write(
                outcomes,
                dict(
                    job,
                    errors=True,
                    issues=[
                        {
                            "severity": "ERROR",
                            "code": "invalid",
                            "detail": "private finding",
                        }
                    ],
                ),
            )
            profiles, issues = summarise(run)
            write(
                run / "summary.json",
                {
                    "release": "guide",
                    "loaded_packages": {},
                    "base": "R4",
                    "validator_sha256": "v",
                    "java_source_sha256": "j",
                    "driver_sha256": "d",
                    "cohort_sha256": pins[arm],
                    "charts": charts,
                    "profiles": profiles,
                    "issue_counts": issues,
                    "unassessed": [
                        {
                            "source": job["source"],
                            "resource_type": "Observation",
                            "count": 1,
                        }
                    ],
                    "outcomes_sha256": digest(outcomes),
                },
            )
        write(
            root / "summary.json",
            {
                "guide_target": "guide",
                "private_tasks_sha256": write(
                    root / "private/tasks.json",
                    [{"status": "matched_value"}, {"status": "excluded"}],
                ),
                "cohort_sha256": pins,
                "inventory": 2,
                "charts": 1,
                "charts_changed": 0,
                "status": {"matched_value": 1, "excluded": 1},
            },
        )

    def test_aggregate_coverage_and_errors_without_findings(self):
        text = comparison(self.root)
        self.assertIn("| adapted | 1 / 2 | 1 | 1 | 0 |", text)
        self.assertIn("| matched_value | 1 |", text)
        self.assertNotIn("private-name", text)
        self.assertNotIn("private finding", text)

    def test_rejects_changed_results_or_different_validator(self):
        run = self.root / "check-original"
        summary = run / "summary.json"
        audit = json.loads(summary.read_text())
        summary.write_text(json.dumps(dict(audit, validator_sha256="other")))
        with self.assertRaisesRegex(ValueError, "validator_sha256"):
            comparison(self.root)
        summary.write_text(json.dumps(audit))
        (run / "outcomes.jsonl").write_text("")
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            comparison(self.root)
