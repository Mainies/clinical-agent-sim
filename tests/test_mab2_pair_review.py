"""An older saved run can be reviewed without the capture, model or FHIR server."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.mab2_pair_review import Review, comparison_points, flags
import test_mab2_trial as fixture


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

    def test_responses_api_keeps_instructions_and_delivered_output(self):
        payload = {
            "instructions": "Synthetic opening",
            "input": [{"type": "function_call_output", "call_id": "x", "output": "<result>"}],
        }
        events = [{"kind": "model_request", "call": 1, "payload": payload}]
        self.assertEqual(comparison_points(events), [("opening messages", payload)])
        _, turns = self.r.turns(events)
        self.assertIn("Synthetic opening", turns[0])
        self.assertIn("&lt;result&gt;", turns[0])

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


class EvidenceReportTests(unittest.TestCase):
    def run_pair(self, *responses):
        case = fixture.PairedTrial()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch.object(fixture.trial.LocalModel, "complete", side_effect=responses):
            self.assertEqual(fixture.trial.run(case.args), 0)
        return Review(case.args.out)

    def test_identical_scores_can_hide_different_evidence(self):
        read = fixture.reply(None, "fhir_read", {"resource_type": "Observation", "id": "o"})
        report = self.run_pair(fixture.reply("[121]"), read, fixture.reply("[121]"))
        self.assertIn("0 questions shown", report.index())
        self.assertIn("1 questions shown", report.index(show="no_read"))
        self.assertIn("1 questions shown", report.index(show="no_match"))
        self.assertIn("0 questions shown", report.index(show="earlier"))
        rows = [r for _, r in report.audit_summary()]
        self.assertEqual(rows[0][2:5], ["1/1 (100%)", 1, 1])
        self.assertEqual(rows[1][2:5], ["1/1 (100%)", 0, 0])
        detail = report.question(0, "", "no_read")
        self.assertIn("Opening messages match", detail)
        self.assertIn("tool choice on call 1", detail)
        self.assertIn("Matching observation in last request", detail)
        self.assertNotIn("[121]", report.index(show="audit"))
        direct = report.audit[("original", "task7_1"), "original"]
        sentinel = {"grade": {"reference": [-1], "passed": True, "status": "pass"}}
        self.assertEqual(flags(sentinel, direct), {"no_read"})

    def test_different_rejected_decisions_and_unavailable_trace(self):
        multiple = fixture.reply(None, "fhir_read", {"resource_type": "Patient", "id": "p"})
        multiple["choices"][0]["message"]["tool_calls"] *= 2
        report = self.run_pair(multiple, fixture.reply(""))
        detail = report.question(0, "", "incomplete")
        self.assertIn("tool choice on call 1", detail)
        self.assertIn("Expected one serial tool call", detail)
        pair = next(iter(report.pairs.values()))
        pair["original"]["stop_reason"] = "stale"
        self.assertIn("1 questions shown", report.index(show="unavailable"))
        self.assertIn("0 questions shown", report.index(show="no_read"))
        rows = [r for _, r in report.audit_summary()]
        self.assertEqual(rows[0][2], "0/1 (0%)")
        self.assertEqual(rows[1][-1], 1)
