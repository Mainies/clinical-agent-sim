"""Contract tests for independent, offline reconstruction of a consultation."""
import copy
import json
import unittest

import test_agent as fixtures
from test_agent import FakeModel, answer, call
from clinical_sim.agent import ChatModel, RunLog
from clinical_sim.events import matched_actions
from clinical_sim.evidence import LOCAL, digest, resources
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import BudgetController, Profile
from clinical_sim.trace_review import TraceError, review, review_directory


class EventTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.AgentTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.events = []
        self.log = RunLog(self.f.temp.name, self.events.append)
        self.search = call('fhir_search', {'resource_type':'Observation','params':{'patient':self.f.patient}})

    def consult(self, model, bad=False, **kwargs):
        engine = ConsultationEngine(Profile(renderer='compact'), transport='inprocess', **kwargs)
        result = engine.run(self.f.access(bad=bad), self.f.config, 'Question', self.log, model=model)
        summary = review_directory(self.log.directory)
        self.assertEqual(summary, review(self.events))
        self.assertEqual(result['status'], summary['status'])
        self.assertNotIn(self.f.patient, json.dumps(summary))
        return summary

    def test_source_clocks_preserve_precision_and_unknown_availability(self):
        relative = {'url':LOCAL+'observed-hour', 'valueDecimal':-1.25}
        proxy = {'url':LOCAL+'time-assurance', 'valueString':'arrival proxy'}
        record = {'resourceType':'Observation','id':'test','extension':[relative,proxy],
                  'meta':{'versionId':'4','lastUpdated':'2026-01-01T00:00:00Z'}}
        receipt = resources({'fhir':record})[0]
        self.assertEqual(receipt['source_time'], {'extension':[relative,proxy]})
        self.assertEqual(receipt['version'],'4')
        record.pop('extension')
        self.assertEqual(resources({'fhir':record})[0]['source_time'], {})
        record['effectiveDateTime'] = '2020-04'
        record['issued'] = '2020-05-01T01:00:00+10:00'
        clocks = resources({'fhir':record})[0]['source_time']
        self.assertEqual(clocks, {k:record[k] for k in ('effectiveDateTime','issued')})

    def test_success_and_repeated_provider_ids(self):
        model = FakeModel([self.search,self.search,call('finish_retrieval',{}),answer()])
        result = self.consult(model)
        self.assertEqual(result['stop_reason'], 'finish_retrieval')
        self.assertEqual([a['response_calls'] for a in result['actions']], [[2,3,4],[3,4]])
        self.assertTrue(all(a['evidence_in_request'] for a in result['actions']))
        self.assertEqual(len({e['event_id'] for e in self.events}), len(self.events))
        with self.assertRaises(RuntimeError):
            self.log.finish(status='completed')
        with self.assertRaises(RuntimeError):
            self.log.emit('graph_node',node='model')

    def test_prepared_responses_wire_body(self):
        model = FakeModel([self.search,answer()])
        model.prepare = ChatModel(self.f.config).prepare
        result = self.consult(model)
        self.assertTrue(result['actions'][0]['evidence_in_request'])
        self.assertIn('input', model.requests[-1])

    def test_ambiguous_or_changed_content_gets_no_credit(self):
        wire = {'messages':[{'role':'tool','tool_call_id':'same','content':'one'}]}
        key = ('same',digest('one'))
        self.assertEqual(matched_actions(wire,{1:key,2:key}), [])
        self.assertEqual(matched_actions(wire,{1:('same',digest('two'))}), [])

    def test_no_retrieval_and_zero_budget_are_distinct(self):
        direct = self.consult(FakeModel([answer()]))
        self.assertEqual((direct['stop_reason'], direct['actions']), ('direct_answer', []))
        from clinical_sim.harness import Limits
        engine = ConsultationEngine(Profile(limits=Limits(actions=0)), transport='inprocess')
        log = RunLog(self.f.temp.name)
        engine.run(self.f.access(), self.f.config, 'Question', log, model=FakeModel([answer()]))
        self.assertEqual(review_directory(log.directory)['stop_reason'], 'action_limit')

    def test_attempts_survive_gateway_failure(self):
        result = self.consult(FakeModel([self.search]),bad=True)
        self.assertEqual(result['status'],'infrastructure_failure')
        self.assertEqual(result['actions'][0]['outcome'],'failed')
        self.assertFalse(result['actions'][0]['evidence_in_request'])

    def test_provider_failure_does_not_confirm_delivery(self):
        class Broken:
            def complete(inner,payload,timeout):
                if payload['messages'][-1]['role'] == 'tool':
                    raise ValueError('provider internals')
                return self.search
        result = self.consult(Broken())
        self.assertEqual(result['status'],'infrastructure_failure')
        self.assertEqual(result['model_calls'],2)
        self.assertFalse(result['actions'][0]['evidence_in_request'])
        self.assertNotIn('provider internals', json.dumps(self.events))

    def test_withheld_and_rejected_are_distinct(self):
        def estimate(messages,tools):
            return 90000 if '[Observation/' in json.dumps(messages) else 100
        result = self.consult(FakeModel([call('unknown',{}),self.search,answer()]),
                              budget=lambda limits: BudgetController(limits,estimate,'fixture'))
        invalid, withheld = result['actions']
        self.assertEqual(invalid['outcome'],'input_error')
        self.assertEqual(withheld['observation'],'limitation')
        self.assertGreater(withheld['retrieved_resources'],0)
        self.assertEqual(withheld['response_calls'],[3])
        self.assertFalse(any(a['evidence_in_request'] for a in result['actions']))

    def test_reject_incomplete_mixed_and_inconsistent_runs(self):
        self.consult(FakeModel([self.search,answer()]))
        for events in (self.events[:-1], self.events[1:], self.events+self.events[-1:]):
            with self.assertRaises(TraceError):
                review(events)
        for kind,key,value in [('started','opening_sha256','wrong'), ('started','instructions_sha256','wrong'),
                               ('tool_attempt','operation','altered'), ('tool_result','arguments',{}),
                               ('policy_decision','decision',{}), ('tool_result','run_id','other'), ('observation','content_sha256','wrong'),
                               ('model_request','payload',{}), ('model_response','observation_actions',[9])]:
            events = copy.deepcopy(self.events)
            next(e for e in events if e['kind']==kind)[key] = value
            with self.assertRaises(TraceError):
                review(events)

    def test_retrieval_is_distinct_from_chart_membership(self):
        ref = next(k for k in self.f.access().expected if k.startswith('Observation/'))
        patient = self.f.access().patient_ref
        self.consult(FakeModel([self.search, answer(f'[{ref}] [{patient}] [Observation/missing]')]))
        citations = self.events[-1]['result']['citations']
        self.assertEqual(citations, {ref: 'retrieved', patient: 'chart_only', 'Observation/missing': 'unresolved'})

    def test_provider_expansion_is_charged_before_dispatch(self):
        model = FakeModel([])
        model.prepare = lambda payload: dict(payload, extra='x' * 70000)
        result = self.consult(model)
        self.assertEqual(result['model_calls'], 0)
        self.assertFalse(model.requests)

    def test_opaque_renderer_cannot_claim_entire_search(self):
        from clinical_sim.rendering import ObservationRenderer

        class CountOnly(ObservationRenderer):
            def render(self, operation, result):
                return 'Search complete'

        ref = next(k for k in self.f.access().expected if k.startswith('Observation/'))
        summary = self.consult(FakeModel([self.search, answer(f'[{ref}]')]), renderer=CountOnly)
        self.assertFalse(summary['actions'][0]['evidence_in_request'])
        self.assertEqual(self.events[-1]['result']['citations'][ref], 'unknown')
