"""Synthetic paired transfer through real MCP, chart scope and trace recording."""

import argparse
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clinical_sim import mab2_au as transfer
from clinical_sim import mab2_trial as trial
from clinical_sim.fhir_access import InfrastructureError
from clinical_sim.snapshot import is_chart_only


def chart():
    patient = {"resourceType": "Patient", "id": "p", "birthDate": "2000-01-01"}
    observation = {
        "resourceType": "Observation",
        "id": "o",
        "status": "final",
        "subject": {"reference": "Patient/p"},
        "code": {
            "coding": [{"system": "http://loinc.org", "code": "GLU", "display": "GLU"}],
            "text": "GLU",
        },
        "effectiveDateTime": "2023-11-13T01:00:00Z",
        "valueQuantity": {"value": 121, "unit": "mg/dL"},
    }
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"resource": r} for r in (patient, observation)],
    }


def reply(content, tool=None, arguments=None):
    message = {"role": "assistant", "content": content}
    if tool:
        message["tool_calls"] = [
            {
                "type": "function",
                "id": tool,
                "function": {"name": tool, "arguments": json.dumps(arguments)},
            }
        ]
    return {
        "model": trial.medgemma.MODEL,
        "usage": {"prompt_tokens": 60, "completion_tokens": 4},
        "choices": [
            {"finish_reason": "tool_calls" if tool else "stop", "message": message}
        ],
    }


class PairedTrial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.args = argparse.Namespace(
            run=root / "paired",
            out=root / "trial",
            checkout=root,
            check=False,
            resume=False,
            limit=None,
            base=trial.medgemma.BASE,
            model=trial.medgemma.MODEL,
        )
        tasks = [
            (
                "original",
                {
                    "id": "task7_1",
                    "mode": "read_only",
                    "label": "Fixture",
                    "instruction": "Latest glucose?",
                    "context": "Use recorded measurements.",
                    "mrn": "p",
                    "sol": "PRIVATE_FIXTURE",
                },
            )
        ]
        with patch.object(transfer, "export_patient", return_value=chart()):
            transfer.build(tasks, "unused", self.args.run, 1, "fixture")
        inventory = patch.object(transfer, "inventory", return_value=tasks)
        inventory.start()
        self.addCleanup(inventory.stop)
        check = patch.object(trial.medgemma, "check_identity")
        self.identity = check.start()
        self.addCleanup(check.stop)

    def results(self):
        return [
            json.loads(line)
            for line in (self.args.out / "results.jsonl").read_text().splitlines()
        ]

    def test_real_mcp_delivers_source_to_both_arms_and_resume_preserves_bad_answer(
        self,
    ):
        query = reply(
            None,
            "fhir_search",
            {"resource_type": "Observation", "params": {"patient": "p", "code": "GLU"}},
        )
        finish = reply(None, "finish_retrieval", {})
        responses = [query, finish, reply("[121]"), query, finish, reply("121")]
        with patch.object(trial.LocalModel, "complete", side_effect=responses) as model:
            self.assertEqual(trial.run(self.args), 0)
            self.args.resume = True
            self.assertEqual(trial.run(self.args), 0)
            self.assertEqual(model.call_count, 6)
            requests = [call.args[0] for call in model.call_args_list]
        self.assertEqual(requests[0], requests[3])
        self.assertEqual(requests[0]["temperature"], 0)
        self.assertFalse(requests[0]["chat_template_kwargs"]["enable_thinking"])
        self.assertNotIn("PRIVATE_FIXTURE", json.dumps(requests))
        self.assertNotIn("private_reference", json.dumps(requests))
        for request in (requests[2], requests[5]):
            self.assertIn("121", json.dumps(request["messages"]))
            self.assertEqual(request["messages"][-1]["content"], trial.FORMAT)
        rows = self.results()
        self.assertEqual([r["grade"]["status"] for r in rows], ["pass", "format"])
        for row in rows:
            self.assertEqual(row["input_tokens"], 180)
            self.assertEqual(row["actions"], 1)
            self.assertTrue((self.args.out / row["trace"]).exists())
            self.assertTrue(
                is_chart_only(self.args.run / row["arm"] / "chart-001/bundle.json")
            )

    def test_infrastructure_is_retryable_without_repeating_completed_arm(self):
        with patch.object(
            trial.LocalModel,
            "complete",
            side_effect=[
                reply("[121]"),
                InfrastructureError("offline"),
                reply("[121]"),
            ],
        ) as model:
            self.assertEqual(trial.run(self.args), 2)
            self.assertIsNone(self.results()[1]["grade"]["passed"])
            self.args.resume = True
            self.assertEqual(trial.run(self.args), 0)
            self.assertEqual(model.call_count, 3)
            self.args.model = "different"
            with self.assertRaisesRegex(ValueError, "identical"):
                trial.run(self.args)

    def test_bounded_directory_and_explicit_generation_request(self):
        records = [
            {
                "resourceType": "Observation",
                "code": {
                    "coding": [
                        {"code": token}
                        for token in [
                            *(f"C{i:03d}" for i in reversed(range(130))),
                            "C001",
                            "x" * 41,
                        ]
                    ]
                },
            }
        ]
        directory = trial.code_directory(records)
        self.assertEqual(directory["codes"], [f"C{i:03d}" for i in range(128)])
        self.assertEqual(directory["omitted"], 3)
        e4b = trial.connection(self.args.base, "google/medgemma-2-E4B-it")
        self.assertFalse(
            trial.LocalModel(e4b).prepare({})["chat_template_kwargs"]["enable_thinking"]
        )
        generic = trial.connection(self.args.base, "other")
        self.assertNotIn("chat_template_kwargs", trial.LocalModel(generic).prepare({}))

    def test_gemma_truncation_and_invalid_frames_are_terminal_and_redacted(self):
        def wire(reason):
            response = reply("<|channel>thought\nPRIVATE_PARTIAL")
            choice = response["choices"][0]
            choice["finish_reason"] = reason
            choice["message"]["reasoning_content"] = "PRIVATE_PARTIAL"
            return io.BytesIO(json.dumps(response).encode())

        with patch("urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = wire("length")
            with self.assertRaises(InfrastructureError):
                trial.ChatModel(trial.medgemma.config()).complete({}, timeout=1)

        with patch("urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = [wire("length"), wire("stop")]
            self.assertEqual(trial.run(self.args), 0)
            self.args.resume = True
            self.assertEqual(trial.run(self.args), 0)
            self.assertEqual(opener.return_value.open.call_count, 2)
        rows = self.results()
        self.assertEqual(
            [r["status"] for r in rows], ["budget_exhausted", "invalid_model_response"]
        )
        for row, reason in zip(rows, ("length", "stop"), strict=True):
            self.assertEqual(row["output_tokens"], 4)
            self.assertFalse(row["grade"]["passed"])
            trace = (self.args.out / row["trace"]).read_text()
            self.assertNotIn("PRIVATE_PARTIAL", trace)
            response = next(
                e["response"]
                for e in map(json.loads, trace.splitlines())
                if e["kind"] == "model_response"
            )
            self.assertEqual(response["choices"][0]["finish_reason"], reason)

    def test_offline_integrity_and_loopback(self):
        self.args.check = True
        self.assertEqual(trial.run(self.args), 0)
        self.identity.assert_not_called()
        self.assertFalse(self.args.out.exists())
        for url in ("https://example.org/v1", "http://127.0.0.1@remote:8000/v1"):
            with self.assertRaises(ValueError):
                trial.connection(url, "x")
        (self.args.run / "adapted/chart-001/bundle.json").write_text("{}")
        with self.assertRaises(ValueError):
            trial.run(self.args)
