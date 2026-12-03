import copy
import json
from pathlib import Path
import tempfile
import unittest
from functools import partial

from clinical_sim.agent import ModelConfig, ChatModel, RunLog, run_agent as graph_run_agent
from clinical_sim.convert import make_bundle, project_patient
from clinical_sim.fhir_access import FhirAccess, InfrastructureError, ToolInputError
from test_conversion import fixture

run_agent = partial(graph_run_agent, tool_transport='inprocess')


def call(name, arguments):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
        "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}}]}


def answer(text="Fixture answer; not a clinical assessment.", finish="stop"):
    return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": text}}]}


class FakeModel:
    def __init__(self, responses):
        self.responses, self.requests = iter(responses), []

    def complete(self, payload, timeout):
        self.requests.append(copy.deepcopy(payload))
        return next(self.responses)


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.bundle, _, self.patient = make_bundle(project_patient(fixture()))
        self.config = ModelConfig(api_key="DO_NOT_LOG_SECRET")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def access(self, bad=False):
        resources = [e["resource"] for e in self.bundle["entry"] if e["resource"]["resourceType"] == "Observation"]
        def transport(url, timeout):
            if bad:
                raise InfrastructureError("Fixture server unavailable")
            return 200, {"resourceType": "Bundle", "type": "searchset", "entry": [{"resource": r} for r in resources]}
        return FhirAccess(self.bundle, transport=transport)

    def test_retrieval_then_reserved_answer_and_gold_isolation(self):
        arguments = {"resource_type": "Observation", "params": {"patient": self.patient}}
        model = FakeModel([call("fhir_search", arguments), call("finish_retrieval", {}), answer()])
        log = RunLog(self.temp.name)
        result = run_agent(self.access(), self.config, "Give a differential.", log, model=model)
        self.assertEqual(result["status"], "completed")
        self.assertEqual((result["actions"], result["model_calls"]), (1, 3))
        self.assertEqual(model.requests[-1]["max_completion_tokens"], 1024)
        self.assertNotIn("tools", model.requests[-1])
        first = json.dumps(model.requests[0])
        self.assertNotIn("Fever", first)
        self.assertNotIn("No recent travel", first)
        self.assertIn("No recent travel", json.dumps(model.requests[-1]))
        trace = (log.directory / "trace.jsonl").read_text()
        self.assertNotIn("PRIVATE_", trace)
        self.assertNotIn("DO_NOT_LOG_SECRET", trace)

    def test_invalid_calls_consume_budget_and_final_call_is_reserved(self):
        model = FakeModel([call("not_a_tool", {}) for _ in range(8)] + [answer()])
        result = run_agent(self.access(), self.config, "Question", RunLog(self.temp.name), model=model)
        self.assertEqual((result["actions"], result["model_calls"]), (8, 9))
        self.assertTrue(result["tool_budget_exhausted"])
        self.assertIn("Unknown tool", json.dumps(model.requests[-1]))

    def test_transport_failure_is_unscored(self):
        model = FakeModel([call("fhir_search", {"resource_type": "Observation", "params": {"patient": self.patient}})])
        result = run_agent(self.access(bad=True), self.config, "Question", RunLog(self.temp.name), model=model)
        self.assertEqual(result["status"], "infrastructure_failure")
        self.assertIsNone(result["clinical_score"])

    def test_output_and_context_exhaustion_are_explicit(self):
        model = FakeModel([answer("Incomplete", "length")])
        result = run_agent(self.access(), self.config, "Question", RunLog(self.temp.name), model=model)
        self.assertEqual(result["status"], "budget_exhausted")
        model = FakeModel([])
        result = run_agent(self.access(), self.config, "Question", RunLog(self.temp.name), model=model,
                           initial_context=10, max_context=20)
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertFalse(model.requests)

    def test_openai_payload_preserves_tool_call_pair_and_disables_storage(self):
        model = ChatModel(self.config)
        body = model.prepare({"messages": [{"role": "system", "content": "System"},
            {"role": "user", "content": "Question"},
            {"role": "assistant", "tool_calls": call("fhir_read", {})["choices"][0]["message"]["tool_calls"]},
            {"role": "tool", "tool_call_id": "call-1", "content": "Evidence"}],
            "max_completion_tokens": 512})
        self.assertFalse(body["store"])
        self.assertEqual(body["reasoning"], {"effort": "none"})
        self.assertEqual(body["input"][-2]["call_id"], body["input"][-1]["call_id"])
        self.assertEqual(body["max_output_tokens"], 512)
        self.assertNotIn("DO_NOT_LOG_SECRET", json.dumps(body))

    def test_read_scope_and_unissued_pagination_rejected_without_http(self):
        access = self.access()
        attempts = [("fhir_read", {"resource_type": "Patient", "id": "other"}),
                    ("fhir_search", {"resource_type": "Observation", "params": {}}),
                    ("fhir_search", {"resource_type": "Observation", "params": {"patient": self.patient, "_include": "*"}}),
                    ("fhir_next_page", {"url": "http://127.0.0.1:8088/fhir?_getpages=forged"})]
        for name, args in attempts:
            with self.assertRaises(ToolInputError):
                access.execute(name, args)
        self.assertFalse(access.audit)

    def test_foreign_or_changed_resources_are_not_delivered(self):
        access = self.access()
        patient = copy.deepcopy(self.bundle["entry"][0]["resource"])
        patient["id"] = "other-patient"
        with self.assertRaises(InfrastructureError):
            access._validate_resource(patient)
        patient = copy.deepcopy(self.bundle["entry"][0]["resource"])
        patient["birthDate"] = "1980-01-01"
        with self.assertRaises(InfrastructureError):
            access._validate_resource(patient)


if __name__ == "__main__":
    unittest.main()
