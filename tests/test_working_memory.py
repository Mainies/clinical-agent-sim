"""A constrained two-page review with and without a deliberate recall."""
import copy
import json
import tempfile
import unittest

from clinical_sim.agent import ChatModel, ModelConfig, RunLog
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import BudgetController, Limits, Profile
from clinical_sim.trace_review import TraceError, review, review_directory
from test_agent import FakeModel, answer, call
from test_ehr_integrity import fixture, search


class MemoryTests(unittest.TestCase):
    def exercise(self, recall, responses_api):
        with tempfile.TemporaryDirectory() as root:
            bundle = fixture()
            records = [entry['resource'] for entry in bundle['entry'][1:]]
            for record in records:
                record['note'] = [{'text': 'synthetic observation ' * 20}]
            link = 'http://127.0.0.1:8088/fhir?_getpages=fixture'
            reads = []

            def transport(url, timeout):
                reads.append(url)
                return 200, search(records[1:]) if url == link else search(records[:1], link)

            def estimate(messages, tools):
                # Only one full observation can remain visible in this fixture.
                count = sum('synthetic observation' in (m.get('content') or '') for m in messages)
                return 100 + count * 40000

            first = call('fhir_search', {'resource_type': 'Observation', 'params': {'patient': 'Patient/p'}})
            sequence = [first, call('fhir_next_page', {'url': link})]
            if recall:
                sequence.append(first)
            model = FakeModel(sequence + [answer('[Observation/o1]')])
            config = ModelConfig(api_key='fixture')
            if responses_api:
                model.prepare = ChatModel(config).prepare
            events = []
            log = RunLog(root, events.append)
            engine = ConsultationEngine(Profile(memory='mask', renderer='compact'), transport='inprocess',
                                        budget=lambda limits: BudgetController(limits, estimate, 'fixture'))
            result = engine.run(FhirAccess(bundle, transport=transport), config, 'Question', log, model=model)
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(len(reads), 2)
            self.assertEqual(result['actions'], len(sequence))
            audit = review_directory(log.directory)['audit']
            self.assertEqual(result['citations']['Observation/o1'], 'retrieved' if recall else 'earlier_only')
            self.assertEqual(audit['delivered_records'], 2)
            self.assertEqual(audit['last_request_records'], 1)
            self.assertEqual(audit['citations_in_last_request'], int(recall))
            self.assertEqual(audit['recalled_actions'], int(recall))
            self.assertEqual(audit['issues'], {'masked': 1 + int(recall)})
            self.assertIn('2 distinct records', str(model.requests[-1]))
            return events

    def test_direct_answer_distinguishes_previous_and_current_sources(self):
        events = self.exercise(False, False)
        changed = copy.deepcopy(events)
        next(e for e in changed if e.get('masked_actions'))['masked_actions'] = []
        with self.assertRaises(TraceError):
            review(changed)

    def test_responses_recall_costs_an_action_and_no_new_http(self):
        events = self.exercise(True, True)
        recalled = next(e for e in events if e.get('recalled_from'))
        self.assertEqual(recalled['http'], [])
        recalled['recalled_from'] = 2
        with self.assertRaises(TraceError):
            review(events)

    def test_prepared_wire_boundary_reserves_synthesis(self):
        # Derive the boundary from this adapter's real envelope, so schema edits
        # cannot invalidate the test by changing a hard-coded byte count.
        bundle = fixture()
        records = [entry['resource'] for entry in bundle['entry'][1:]]
        config = ModelConfig(api_key='fixture', api_style='chat_completions')

        def run(cap):
            model = ChatModel(config)
            replies = FakeModel([call('fhir_search', {'resource_type': 'Observation',
                                                       'params': {'patient': 'Patient/p'}}), answer()])
            model.complete = replies.complete
            profile = Profile(renderer='compact', limits=Limits(context_initial=cap, context_max=cap))
            chart = FhirAccess(bundle, transport=lambda url, timeout: (200, search(records)))
            with tempfile.TemporaryDirectory() as root:
                log = RunLog(root)
                result = ConsultationEngine(profile, transport='inprocess').run(chart, config, 'Question', log, model)
                review_directory(log.directory)
            self.assertEqual(result['status'], 'completed', result)
            return result, replies.requests[-1]

        _, full = run(65536)
        cap = len(json.dumps(full, ensure_ascii=False).encode()) + 2048 - 1
        result, final = run(cap)
        self.assertEqual(result['stop_reason'], 'context_limit')
        self.assertNotIn('tools', final)
        self.assertEqual(result['audit']['last_request_records'], 2)
