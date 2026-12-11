"""An older saved run can be reviewed without the capture, model or FHIR server."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.mab2_pair_review import Review


class TaskReviewTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.trial = Path(temp.name)
        questions = [
            {"suite": "original", "id": f"task2_{i}", "chart": "chart-001"}
            for i in range(4)
        ]
        (self.trial / "plan.json").write_text(
            json.dumps({"model": {"model": "fixture"}, "questions": questions})
        )
        rows = []
        statuses = [
            ("incorrect", "pass"),
            ("pass", "incomplete"),
            ("unscored", "pass"),
            ("pass", None),
        ]
        for q, grades in zip(questions, statuses, strict=True):
            for arm, status in zip(("original", "adapted"), grades, strict=True):
                if status is None:
                    continue
                rows.append(
                    {
                        **q,
                        "arm": arm,
                        "trace": "traces/" + arm + "/trace.jsonl",
                        "answer": "[10]",
                        "status": "completed",
                        "grade": {
                            "status": status,
                            "passed": None
                            if status == "unscored"
                            else status == "pass",
                            "reference": [10],
                        },
                        "actions": 1,
                        "model_calls": 2,
                        "stop_reason": "direct_answer",
                    }
                )
        (self.trial / "results.jsonl").write_text("\n".join(map(json.dumps, rows)))
        self.r = Review(self.trial)

    def test_denominators_and_flip_filters(self):
        _, row = next(self.r.summary())
        self.assertEqual(row[1:], ["2/3 (67%)", "2/3 (67%)", 1, 1, 2])
        self.assertIn("2 questions shown", self.r.index())
        gained = self.r.index(group="original/task2", show="gain")
        self.assertIn("task2_0", gained)
        self.assertNotIn("task2_1", gained)
        self.assertIn("4 questions shown", self.r.index(show="all"))

    def test_side_by_side_actual_request_and_trace_binding(self):
        for arm in ("original", "adapted"):
            events = [
                {
                    "kind": "workspace_context",
                    "plan_sha256": self.r.pin,
                    "suite": "original",
                    "task_id": "task2_0",
                    "case_id": "chart-001",
                    "arm": arm,
                },
                {"kind": "started", "question": "What age?"},
                {
                    "kind": "model_request",
                    "payload": {
                        "messages": [{"role": "tool", "content": arm + " evidence"}]
                    },
                },
                {
                    "kind": "policy_decision",
                    "decision": {
                        "tool_calls": [
                            {"function": {"name": "fhir_read", "arguments": "<script>"}}
                        ]
                    },
                },
                {
                    "kind": "finished",
                    "result": {"status": "completed", "answer": "[10]"},
                },
            ]
            path = self.trial / "traces" / arm / "trace.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text("\n".join(map(json.dumps, events)))
        html = self.r.question(0, "", "changed")
        for text in (
            "original evidence",
            "adapted evidence",
            "What age?",
            "AU gain",
            "&lt;script&gt;",
        ):
            self.assertIn(text, html)
        self.assertNotIn("<script>", html)
        self.assertIn("Trace unavailable", self.r.question(1, "", "changed"))
