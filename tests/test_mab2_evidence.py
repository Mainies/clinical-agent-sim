"""Exercise real paired-trial receipts with a scripted local provider and synthetic chart."""

from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from clinical_sim.events import RunLog
from clinical_sim.fhir_access import InfrastructureError
from clinical_sim.harness import BudgetController
from clinical_sim.mab2_chart import frozen_access
from clinical_sim.navigation import OBSERVATION_CATEGORY
from scripts.mab2_evidence import analyse
from test_mab2_trial import chart, reply, trial


PATIENT = reply(None, "fhir_read", {"resource_type": "Patient", "id": "p"})
GLUCOSE = reply(None, "fhir_read", {"resource_type": "Observation", "id": "o"})


class EvidenceTests(unittest.TestCase):
    def trace(self, *decisions, task="task7_1", bundle=None, page_cost=None):
        options = {}
        if page_cost:
            def estimate(messages, tools):
                # Charge whole clinical results, excluding masked placeholders.
                return 100 + page_cost * sum(
                    m["role"] == "tool" and "Content masked" not in m["content"]
                    for m in messages
                )

            options["budget"] = lambda limits: BudgetController(limits, estimate, "fixture")
        engine = trial.ConsultationEngine(
            trial.PROFILE, provider=trial.LocalModel, transport="inprocess",
            final_instruction=trial.FORMAT, **options
        )
        events = []
        with TemporaryDirectory() as directory, patch.object(
            trial.LocalModel, "complete", side_effect=decisions
        ):
            log = RunLog(directory, events.append)
            log.emit("workspace_context", suite="original", task_id=task)
            engine.run(
                frozen_access(bundle or chart(), chart_only=False),
                trial.medgemma.config(), "Synthetic question", log,
            )
        return events

    def test_direct_answer_and_empty_search_have_different_read_receipts(self):
        direct = analyse(self.trace(reply("[121]")), "original", "task7_1")
        self.assertTrue(direct.zero_read)
        self.assertEqual((direct.category, direct.records, direct.calls), ("none", 0, 1))
        invalid = reply(None, "fhir_read", {"resource_type": "Patient", "id": "foreign"})
        empty = reply(None, "fhir_search", {
            "resource_type": "Observation", "params": {"patient": "p", "code": "ABSENT"}
        })
        events = self.trace(invalid, empty, reply("PRIVATE_ANSWER"))
        result = analyse(events, "original", "task7_1")
        self.assertFalse(result.zero_read)
        self.assertEqual((result.invalid, result.empty, result.records), (1, 1, 0))
        self.assertNotIn("PRIVATE_ANSWER", repr(result))

    def test_age_requires_a_full_dob_and_returned_request(self):
        events = self.trace(PATIENT, reply("[23]"), task="task2_1")
        result = analyse(events, "original", "task2_1")
        self.assertEqual((result.category, result.last_relevant), ("present", 1))
        self.assertNotIn("2000-01-01", repr(result))
        bundle = chart()
        bundle["entry"][0]["resource"]["birthDate"] = "2000"
        partial = self.trace(PATIENT, reply("[23]"), task="task2_1", bundle=bundle)
        self.assertEqual(analyse(partial, "original", "task2_1").category, "none")
        failed = self.trace(PATIENT, InfrastructureError("offline"), task="task2_1")
        receipt = analyse(failed, "original", "task2_1")
        self.assertEqual((receipt.records, receipt.calls), (0, 2))
        self.assertFalse(receipt.zero_read)
        self.assertEqual(receipt.stop_reason, "infrastructure_failure")

    def test_masked_withheld_and_recalled_sources(self):
        masked = self.trace(GLUCOSE, PATIENT, reply("[121]"), page_cost=40000)
        result = analyse(masked, "original", "task7_1")
        self.assertEqual((result.category, result.masked, result.relevant), ("earlier", 1, 1))
        self.assertEqual((result.last_records, result.last_relevant), (1, 0))
        recalled = self.trace(GLUCOSE, PATIENT, GLUCOSE, reply("[121]"), page_cost=40000)
        result = analyse(recalled, "original", "task7_1")
        self.assertEqual((result.category, result.records, result.relevant), ("present", 2, 1))
        withheld = self.trace(GLUCOSE, reply("[121]"), page_cost=80000)
        result = analyse(withheld, "original", "task7_1")
        self.assertEqual((result.category, result.withheld, result.records), ("none", 1, 0))

    def test_paged_search_and_view_only_credit_returned_rows(self):
        bundle = chart()
        first = bundle["entry"][1]
        first["resource"]["category"] = [
            {"coding": [{"system": OBSERVATION_CATEGORY, "code": "laboratory"}]}
        ]
        second = deepcopy(first)
        second["resource"]["id"] = "second"
        bundle["entry"].append(second)
        search = reply(None, "fhir_search", {
            "resource_type": "Observation", "params": {"patient": "p", "_count": "1"}
        })
        view = reply(None, "chart_review", {"view": "lab_trends", "limit": 1})
        for call, pages, views in [(search, 1, 0), (view, 0, 1)]:
            events = self.trace(call, reply("[121]"), bundle=bundle)
            result = analyse(events, "original", "task7_1")
            self.assertEqual((result.last_relevant, result.last_records), (1, 1))
            self.assertEqual((result.unread_pages, result.partial_views), (pages, views))
            last = next(e for e in reversed(events) if e["kind"] == "model_response")
            last["observation_actions"] = []
            with self.assertRaises(ValueError):
                analyse(events, "original", "task7_1")

    def test_panel_link_does_not_expose_the_linked_measurement(self):
        bundle = chart()
        panel = {
            "resourceType": "Observation",
            "id": "panel",
            "subject": {"reference": "Patient/p"},
            "code": {"text": "Chemistry panel"},
            "category": [
                {"coding": [{"system": OBSERVATION_CATEGORY, "code": "laboratory"}]}
            ],
            "hasMember": [{"reference": "Observation/o"}],
        }
        bundle["entry"].append({"resource": panel})
        view = reply(None, "chart_review", {"view": "lab_trends", "query": "panel"})
        events = self.trace(view, reply("[121]"), bundle=bundle)
        result = analyse(events, "original", "task7_1")
        self.assertEqual((result.records, result.category), (1, "none"))
