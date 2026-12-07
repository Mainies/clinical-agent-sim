"""Synthetic contract tests. No clinical records or hosted model required."""
import base64
from dataclasses import replace
import contextlib
import io
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import urllib.request

from clinical_sim import consult
from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.app import Workspace
from clinical_sim.capabilities import Preset, Skill
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import BudgetController, Limits, Profile
from clinical_sim.rendering import ObservationRenderer, resource_text
import test_agent as fixtures
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.AgentTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root = Path(self.f.temp.name)
        self.path = self.root / 'bundle.json'
        self.path.write_text(json.dumps(self.f.bundle))
        self.events = []
        self.log = RunLog(self.root, self.events.append)

    def test_profiles_and_permissions(self):
        root = Path(__file__).resolve().parents[1]
        raw = Profile.load(root / 'config/raw_fhir.json')
        self.assertEqual(raw, Profile(renderer='raw_fhir', context_strategy='legacy'))
        compact = Profile.load(root / 'config/compact.json')
        self.assertEqual(replace(compact, skills=()), Profile(renderer='compact', chart_index=True))
        self.assertEqual([(s.name, s.version, s.requires) for s in compact.skills],
                         [('clinical_consultation', '2', ())])
        self.assertIn(compact.skills[0].instruction, compact.messages(self.f.access(), 'Question')[0]['content'])
        with self.assertRaises(ValueError):
            Profile(tools=('fhir_read',), skills=(Skill('test', '1', 'Example', ('fhir_search',)),))
        with self.assertRaises(ValueError):
            Profile(presets=(Preset('finish_retrieval', '1', 'Example', 'fhir_read', {}),))
        with self.assertRaises(ValueError):
            Profile(presets=(Preset('example', '1', 'Example', 'write', {}),))
        with self.assertRaises(ValueError):
            Limits(actions=-1)

    def test_compact_fidelity_and_raw_escape(self):
        text = 'Exact synthetic narrative ' * 20
        row = {'comments': text, 'flag': 'unconfirmed'}
        r = dict(resourceType='Observation', id='example', status='unknown', meta={'versionId': '7'},
                 effectiveDateTime='2020-01-01', valueQuantity={'value': 0, 'unit': 'mg', 'comparator': '<'},
                 referenceRange=[{'text': 'source range'}], note=[{'text': text}],
                 component=[{'valueBoolean': False}, {'dataAbsentReason': {'text': 'missing'}}],
                 extension=[{'url': 'example/available-hour', 'valueDecimal': -2},
                            {'url': 'example/source-row', 'valueString': json.dumps(row, separators=(',', ':'))}])
        doc = dict(resourceType='DocumentReference', id='doc', content=[{'attachment': {
            'contentType': 'text/plain', 'data': base64.b64encode('Original Δ'.encode()).decode()}}])
        body = dict(resourceType='Bundle', link=[dict(relation='next', url='exact-next')],
                    entry=[dict(resource=r, fullUrl='redundant'), dict(resource=doc)])
        result = dict(http_status=200, fhir=body, decoded_attachments=[{'text': 'Original Δ'}])
        before = json.dumps(result)
        renderer = ObservationRenderer('compact')
        view = renderer.render('fhir_search', result)
        for token in ('[Observation/example]', 'unknown', 'versionId', '2020-01-01', '<0 "mg"',
                      'source range', 'false', 'missing', 'available-hour', '-2', 'unconfirmed',
                      '/note/0/text', 'exact-next', 'Original Δ'):
            self.assertIn(token, view)
        self.assertEqual(view.count(text), 1)
        self.assertEqual(view.count('Original Δ'), 1)
        self.assertNotIn('redundant', view)
        self.assertLess(len(view.encode()), len(before.encode()))
        self.assertEqual(json.dumps(result), before)
        self.assertEqual(json.loads(renderer.render('fhir_read', result)), result)

    def test_withheld_observation_and_reserved_answer(self):
        def estimate(messages, tools):
            return 90000 if any('chart marker' in m.get('content', '') for m in messages if m.get('content')) else 100
        class Marker(ObservationRenderer):
            def render(self, operation, result):
                return 'chart marker'
        model = FakeModel([call('fhir_search', {'resource_type': 'Observation', 'params': {'patient': self.f.patient}}), answer()])
        engine = ConsultationEngine(transport='inprocess', renderer=Marker,
                    budget=lambda limits: BudgetController(limits, estimate, 'fixture'))
        result = engine.run(self.f.access(), self.f.config, 'Question', self.log, model)
        self.assertEqual(result['stop_reason'], 'observation_withheld')
        self.assertNotIn('chart marker', json.dumps(model.requests))
        self.assertIn('Response withheld', json.dumps(model.requests[-1]))
        self.assertNotIn('tools', model.requests[-1])
        self.assertTrue(next(e for e in self.events if e['kind'] == 'observation')['withheld'])

    def test_search_outage_stops_before_another_model_call(self):
        access = self.f.access()
        access.transport = lambda url, timeout: (503, {'resourceType': 'OperationOutcome'})
        model = FakeModel([call('fhir_search', {'resource_type': 'Observation', 'params': {'patient': self.f.patient}})])
        result = ConsultationEngine(transport='inprocess').run(access, self.f.config, 'Question', self.log, model)
        self.assertEqual(result['status'], 'infrastructure_failure')
        self.assertIsNone(result['clinical_score'])
        self.assertFalse(any(e['kind'] == 'observation' for e in self.events))

    def test_context_routes_to_synthesis_if_only_final_fits(self):
        def estimate(messages, tools):
            return 66000 if tools and any(m['role'] == 'tool' for m in messages) else 34000
        model = FakeModel([call('fhir_search', {'resource_type': 'Observation', 'params': {'patient': self.f.patient}}), answer()])
        engine = ConsultationEngine(Profile(renderer='compact'), transport='inprocess',
                    budget=lambda limits: BudgetController(limits, estimate, 'fixture'))
        result = engine.run(self.f.access(), self.f.config, 'Question', self.log, model)
        self.assertEqual(result['stop_reason'], 'context_limit')
        self.assertNotIn('tools', model.requests[-1])
        self.assertIn('[Observation/', json.dumps(model.requests[-1]))
        self.assertEqual(sum(e['kind'] == 'context_growth' for e in self.events), 1)

    def test_anonymous_search_warning_survives_projection(self):
        warning = {'resourceType': 'OperationOutcome', 'issue': [{'severity': 'warning', 'code': 'incomplete'}]}
        result = {'fhir': {'resourceType': 'Bundle', 'entry': [{'resource': warning}]}}
        self.assertIn('incomplete', ObservationRenderer('compact').render('fhir_search', result))

    def test_policy_is_replaceable_and_metered(self):
        class Policy:
            name, version = 'fixture', '2'
            async def decide(self, messages, tools, complete, final):
                await complete(messages)
                return await complete(messages)
        model = FakeModel([answer(), answer()])
        engine = ConsultationEngine(Profile(policy='fixture'), policy=Policy(), transport='inprocess')
        result = engine.run(self.f.access(), self.f.config, 'Question', self.log, model)
        self.assertEqual(result['status'], 'budget_exhausted')
        self.assertEqual(len(model.requests), 1)

    def test_browser_and_headless_share_profile_and_requests(self):
        models = []
        def provider(config):
            models.append(FakeModel([answer()]))
            return models[-1]
        def factory(profile):
            return ConsultationEngine(profile, provider=provider, transport='inprocess')
        with patch.object(ModelConfig, 'from_env', return_value=self.f.config):
            workspace = Workspace(self.path, runs=self.root, engine=factory(Profile.load(Path(__file__).resolve().parents[1] / 'config/compact.json')))
            identity = workspace.start('agent', 'Question')['run_id']
            deadline = time.monotonic() + 5
            while workspace.active and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(workspace.runs[identity]['result']['status'], 'completed')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(consult.main(['--bundle', str(self.path), '--runs', str(self.root),
                                              '--question', 'Question'], engine_factory=factory), 0)
        self.assertEqual(models[0].requests, models[1].requests)

    def test_stdio_preset_and_skill_share_scope_and_budget(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        access = fixture.workspace.access()
        profile = Profile(renderer='compact', chart_index=True, limits=Limits(actions=2, final_output=777),
                          presets=(Preset('examples', '1', 'Synthetic observations', 'fhir_search',
                                          {'resource_type': 'Observation'}),),
                          skills=(Skill('example', '1', 'Quote only source values.', ('examples',)),))
        model = FakeModel([call('examples', {'params': {'patient': 'foreign'}}),
                           call('examples', {'params': {'patient': 'fixture-patient'}}), answer()])
        result = ConsultationEngine(profile).run(access, self.f.config, 'Question', self.log, model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['stop_reason'], 'action_limit')
        self.assertEqual(len(fixture.requests), 1)
        self.assertEqual(model.requests[-1]['max_completion_tokens'], 777)
        transcript = json.dumps(model.requests[-1]['messages'])
        for token in ('Snapshot resource counts', 'Quote only source values', 'tool_error', '[Observation/'):
            self.assertIn(token, transcript)
        self.assertNotIn('tools', model.requests[-1])
        self.assertTrue(any(e.get('delivered_tool_calls') for e in self.events))
        with urllib.request.urlopen(fixture.url + '/api/record-preview?ref=Patient/fixture-patient') as response:
            self.assertEqual(json.load(response)['text'], resource_text(access.expected[access.patient_ref]))
