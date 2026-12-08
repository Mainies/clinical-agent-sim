"""Synthetic checks for the local Chen port. No chart, model or network required."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from clinical_sim.mab2 import (
    FHIR,
    BenchmarkHTTP,
    Model,
    calculate,
    check,
    episode,
    select,
)


def reply(name, **args):
    call = {
        "id": "a",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }
    return {"choices": [{"message": {"tool_calls": [call]}}]}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.http = BenchmarkHTTP()
        self.model = Model(8000, "fixture")
        self.finish = Mock()
        self.finish.json_schema.return_value = {
            "type": "function",
            "name": "finish",
            "parameters": {},
        }
        self.finish.input_schema.model_validate.side_effect = lambda data: (
            SimpleNamespace(**data)
        )
        self.finish.side_effect = lambda inputs: inputs.value
        self.tools = {"finish": self.finish}
        self.task = {
            "id": "task1_1",
            "instruction": "Test",
            "context": "Synthetic",
            "sol": "private",
        }
        self.grade = Mock(return_value=True)

    def run_case(self, *replies):
        self.model.chat = Mock(side_effect=replies)
        return episode(
            self.model, "system", self.task, self.tools, self.grade, self.http
        )

    def test_serial_history_and_private_grading(self):
        row = self.run_case(
            reply("calculator", expression="(3+4)*2"), reply("finish", value=[14])
        )
        self.assertTrue(row["score"])
        self.assertEqual(row["messages"][3]["content"], "14")
        self.assertNotIn("private", json.dumps(row["messages"]))
        self.assertEqual(self.grade.call_args.args[1][-1]["value"], [14])

    def test_probe_exercises_continuation(self):
        self.model.request = Mock(return_value={"data": [{"id": "fixture"}]})
        self.model.chat = Mock(
            side_effect=[
                reply("calculator", expression="730+1"),
                reply("finish", value=[731]),
            ]
        )
        check(self.model, self.tools)
        self.assertEqual(self.model.chat.call_args.args[0][-1]["content"], "731")

    def test_protocol_failures_never_reach_grader(self):
        call = reply("finish", value=[])
        call["choices"][0]["message"]["tool_calls"] *= 2
        self.assertFalse(self.run_case(call)["score"])
        self.assertEqual(
            self.run_case(*[reply("calculator", expression="1")] * 8)["status"],
            "step_limit",
        )
        self.assertEqual(
            self.run_case(reply("calculator", expression="__import__('os')"))["status"],
            "invalid_call",
        )
        self.grade.assert_not_called()

    def test_transport_and_grading_errors_are_unscored(self):
        self.assertIsNone(self.run_case(TimeoutError())["score"])
        self.grade.side_effect = ValueError
        self.assertIsNone(self.run_case(reply("finish", value=[1]))["score"])

        def swallow(*_):
            try:
                self.http.get("https://example.invalid/fhir/Patient")
            except ValueError:
                return False

        self.grade.side_effect = swallow
        self.assertIsNone(self.run_case(reply("finish", value=[1]))["score"])

    @patch.object(requests.Session, "send")
    def test_orders_never_hit_wire_and_reads_cannot_redirect(self, send):
        result = self.http.post(
            FHIR + "Observation", json={"resourceType": "Observation"}
        )
        self.assertFalse(result.json()["persisted"])
        send.assert_not_called()
        send.return_value.status_code = 302
        with self.assertRaises(RuntimeError):
            self.http.get(FHIR + "Patient")
        self.assertFalse(send.call_args.kwargs["allow_redirects"])
        self.assertTrue(self.http.events[-1]["failed"])

    def test_family_sampling_is_nested(self):
        tasks = [{"id": f"task{i}_{j}"} for i in range(1, 11) for j in range(2)]
        self.assertEqual(select(tasks, 1), select(tasks, 2)[:10])
        with self.assertRaises(ValueError):
            select(tasks, 3)
        with self.assertRaises(ValueError):
            calculate("2**999999")


class ReportTests(unittest.TestCase):
    def test_invalid_fields_without_values(self):
        from pydantic import BaseModel

        from clinical_sim.mab2_report import describe

        class Finish(BaseModel):
            value: list[int]

        tools = {"finish": SimpleNamespace(input_schema=Finish)}
        message = reply("finish", value="private")["choices"][0]["message"]
        message["role"] = "assistant"
        row = {
            "id": "task2_private",
            "status": "invalid_call",
            "messages": [message] * 2,
        }
        outcome, line = describe(row, tools)
        self.assertEqual(outcome, "invalid_call")
        self.assertIn("value=list_type", line)
        self.assertIn("repeated_calls=1", line)
        self.assertNotIn("private", line)
        row["status"] = "missing_or_multiple_calls"
        message["tool_calls"] *= 2
        self.assertEqual(describe(row, tools)[0], "multiple_calls")
        message["tool_calls"] = []
        self.assertEqual(describe(row, tools)[0], "no_call")


class PairingTests(unittest.TestCase):
    def test_excludes_incomplete_pairs_and_keeps_discordant_counts(self):
        from clinical_sim.mab2_compare import paired

        left = {"a": {"score": False}, "b": {"score": True}, "c": {"score": None}}
        right = {"a": {"score": True}, "b": {"score": False}, "c": {"score": True}}
        result = paired(left, right, ["a", "b", "c", "missing"])
        self.assertEqual(result["paired"], 2)
        self.assertEqual(result["excluded"], 2)
        self.assertEqual(result["gained"], 1)
        self.assertEqual(result["lost"], 1)
        self.assertEqual(result["delta_percentage_points"], 0)


class TraceTests(unittest.TestCase):
    def test_local_batch_and_result_are_distinguished(self):
        import io
        import tempfile
        from contextlib import redirect_stdout
        from pathlib import Path

        from clinical_sim.mab2 import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs/mab2/run/mcp-flat"
            root.mkdir(parents=True)
            schema = {"type": "object", "properties": {"patient": {"type": "string"}}}
            manifest = {
                "arm": "mcp-flat",
                "tools": [{"function": {"name": "search", "parameters": schema}}],
            }
            (root / "manifest.json").write_text(json.dumps(manifest))
            call = reply("search", patient="example")["choices"][0]["message"][
                "tool_calls"
            ][0]
            bad = reply("search", patient=123)["choices"][0]["message"]["tool_calls"][0]
            messages = [
                {"role": "user", "content": "Synthetic question"},
                {"role": "assistant", "tool_calls": [call]},
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": "synthetic result",
                },
                {"role": "assistant", "tool_calls": [call, bad]},
            ]
            row = {
                "id": "task6_demo",
                "score": False,
                "status": "missing_or_multiple_calls",
                "messages": messages,
                "http": [{"stage": "grader", "url": "private-reference"}],
            }
            (root / "episodes.jsonl").write_text(json.dumps(row) + "\n" + '{"partial":')
            out = io.StringIO()
            with (
                patch("sys.argv", ["mab2", "--root", tmp, "trace", "6", "--multiple"]),
                redirect_stdout(out),
            ):
                main()
            text = out.getvalue()
            self.assertIn("None of these calls ran", text)
            self.assertIn("same arguments as 1.1", text)
            self.assertIn("patient (int) failed type", text)
            self.assertEqual(text.count("synthetic result"), 1)
            self.assertNotIn("private-reference", text)
