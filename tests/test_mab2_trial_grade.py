import json
import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from clinical_sim.mab2 import PIN
from clinical_sim.mab2_trial_grade import compare_native, grade, report


def row(arm="original", answer="[70, -1]", failure=None):
    return {
        "suite": "new",
        "id": "task3_fixture",
        "chart": "chart-001",
        "arm": arm,
        "answer": answer,
        "grade": grade("new", "task3_fixture", [70, -1], answer, failure=failure),
        "trace": "private/fixture.json",
    }


class TrialGrading(unittest.TestCase):
    def test_numeric_and_missing_rules(self):
        for family in (2, 4, 7):
            self.assertFalse(
                grade("original", f"task{family}_a", [1], "[1.01]")["passed"]
            )
        self.assertFalse(grade("original", "task6_a", [0], "[0.1]")["passed"])
        self.assertTrue(grade("new", "task3_a", [0, -1], "[0.1,-1]")["passed"])
        self.assertFalse(grade("new", "task3_a", [0, -1], "[0,-0.99]")["passed"])
        near = grade("original", "task6_a", [-1], "[-0.99]")
        self.assertTrue(near["passed"])
        self.assertFalse(near["missing_markers_match"])
        self.assertEqual(row()["grade"]["missing"], "partial")
        with self.assertRaises(ValueError):
            grade("new", "task4_a", [1], "[1]")

    def test_format_and_failure_denominators(self):
        for answer in (
            "",
            "70",
            "(70,-1)",
            "[70, null]",
            "[true,-1]",
            "[70]",
            "[NaN,-1]",
            "[1e400,-1]",
            '["70",-1]',
            "[70,-1] with explanation",
        ):
            self.assertEqual(row(answer=answer)["grade"]["status"], "format")
        self.assertIsNone(row(failure="infra")["grade"]["passed"])
        self.assertFalse(row(failure="limit")["grade"]["passed"])

    def test_paired_markdown(self):
        first = row(answer="[link](https://invalid/) | <script>")
        text = report([first, row("adapted")])
        self.assertIn("Only adapted passed | 1", text)
        self.assertIn("[trace](private/fixture.json)", text)
        self.assertNotIn("<script>", text)
        self.assertNotIn("[link](", text)
        self.assertIn(
            "At least one arm absent or unscored | 1",
            report([row(), row("adapted", failure="infra")]),
        )
        with self.assertRaises(ValueError):
            report([row(), row()])
        with self.assertRaises(ValueError):
            report([row(), dict(row("adapted"), chart="other")])

    @unittest.skipUnless(os.getenv("MAB2_CHECKOUT"), "requires pinned upstream")
    def test_released_replay_preserves_original_syntax_and_infra(self):
        from clinical_sim.mab2_au import inventory

        checkout = Path(os.environ["MAB2_CHECKOUT"])
        task = next(
            t
            for suite, t in inventory(checkout)
            if suite == "new" and t["mode"] == "read_only"
        )
        question = task["id"]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.mab2_au_grader._get") as get,
        ):
            root = Path(tmp)
            get.return_value = {
                "resourceType": "Bundle",
                "type": "searchset",
                "entry": [],
            }
            (root / "private").mkdir()
            target = [-1, -1]
            ledger = json.dumps(
                [
                    {
                        "suite": "new",
                        "id": question,
                        "chart": "chart-001",
                        "status": "matched_sentinel",
                        "private_reference": {"original": target, "adapted": target},
                    }
                ]
            ).encode()
            (root / "private/tasks.json").write_bytes(ledger)
            summary = json.dumps(
                {"commit": PIN, "private_tasks_sha256": sha256(ledger).hexdigest()}
            ).encode()
            (root / "summary.json").write_bytes(summary)
            (root / "plan.json").write_text(
                json.dumps(
                    {
                        "transfer_sha256": sha256(summary).hexdigest(),
                        "questions": [
                            {"suite": "new", "id": question, "chart": "chart-001"}
                        ],
                    }
                )
            )
            answer = "(None,-1)"
            rows = [
                dict(
                    row(arm, answer),
                    id=question,
                    grade=grade("new", question, target, answer, failure=failure),
                )
                for arm, failure in (("original", None), ("adapted", "infra"))
            ]
            (root / "results.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows)
            )
            dest = root / "compare.md"
            counts = compare_native(checkout, root, root, 18080, dest)
            self.assertEqual(counts, {"disagree": 1, "skipped": 1})
            self.assertIn("format | Accepted", dest.read_text())
            self.assertEqual(dest.stat().st_mode & 0o077, 0)
            get.assert_called_once()
            (root / "private/tasks.json").write_text("[]")
            with self.assertRaises(ValueError):
                compare_native(checkout, root, root, 18080, root / "other.md")
