"""Conversation boundaries using synthetic records and an in-memory provider."""
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from clinical_sim.app import Workspace
from clinical_sim.agent import ModelConfig
from clinical_sim.graph_runner import ConsultationEngine
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


class ConversationTests(unittest.TestCase):
    def setUp(self):
        f = Fixture()
        self.addCleanup(f.close)
        with patch.object(ModelConfig, 'from_env', return_value=ModelConfig()):
            self.w = Workspace(Path(f.temp.name)/'bundle.json', f.fhir_base,
                               runs=Path(f.temp.name)/'runs', model_picker=True)
        self.w.configure('synthetic-only')
        self.prompts = []

        def answer(access, config, prompt, log):
            self.prompts.append(prompt)
            log.finish(status='completed', answer='Synthetic answer', clinical_score=None)
        self.w.engine.run = answer

    def ask(self, text, parent=None):
        identity = self.w.start('agent', text, expected_model='gpt-6-luna', parent=parent)['run_id']
        for _ in range(100):
            if not self.w.active:
                return identity
            time.sleep(.01)
        self.fail('Run did not finish')

    def test_history_and_fresh_start(self):
        first = self.ask('Original question')
        second = self.ask('Follow-up', first)
        self.assertIn('Original question', self.prompts[-1])
        self.assertIn('Synthetic answer', self.prompts[-1])
        self.assertEqual(self.w.events(second,0)['history'], [
            dict(question='Original question',answer='Synthetic answer')])
        self.assertEqual(self.w.events(second,0)['question'],'Follow-up')
        self.assertNotIn('history',self.w.events(second,1))
        self.ask('Independent')
        self.assertEqual(self.prompts[-1],'Independent')

    def test_citation_access_follows_delivered_evidence_across_turns(self):
        ref = 'Observation/fixture-result-0'
        response = f'Synthetic finding [{ref}]'
        model = FakeModel([
            call('fhir_read', {'resource_type': 'Observation', 'id': 'fixture-result-0'}),
            answer(response), answer(response), answer(response),
        ])
        self.w.engine = ConsultationEngine(self.w.profile, provider=lambda config: model,
                                           transport='inprocess')
        first = self.ask('Read the finding')
        followup = self.w.events(self.ask('Explain it', first), 0)
        fresh = self.w.events(self.ask('Independent question'), 0)

        self.assertEqual(followup['history'][0]['citations'], {ref: 'retrieved'})
        self.assertEqual(followup['result']['citations'], {ref: 'carried'})
        self.assertEqual(fresh['history'], [])
        self.assertEqual(fresh['result']['citations'], {ref: 'chart_only'})
        self.assertNotIn('citations', self.w.conversation(first)[0])

    def test_reuse_only_delivered_successful_results_from_parent_branch(self):
        from clinical_sim.evidence import digest

        def answer(access, config, prompt, log):
            self.prompts.append(prompt)
            if prompt == 'Ward question':
                for action, content, outcome, withheld in [
                        (1, '[Observation/o1] synthetic finding', 'success', False),
                        (2, 'withheld-secret', 'success', True),
                        (3, 'undelivered-secret', 'success', False),
                        (4, 'failed-secret', 'http_error', False),
                        (5, '[Observation/o1] synthetic finding', 'success', False),
                        (6, 'large-secret' * 4000, 'success', False)]:
                    log.emit('tool_result', action=action, arguments={'resource_type':'Observation'}, outcome=outcome,
                             result={'fhir': {'link': [{'relation': 'next', 'url': 'fixture'}]}})
                    log.emit('observation', action=action, name='fhir_search', withheld=withheld,
                             observation={'content':content}, content_sha256=digest(content))
                log.emit('model_response', observation_actions=[1,2,4,5,6])
            log.finish(status='completed', answer='Synthetic answer', clinical_score=None)
        self.w.engine.run = answer
        first = self.ask('Ward question')
        second = self.ask('Is isolation indicated?', first)
        self.ask('Has isolation already been ordered?', second)
        prompt = self.prompts[-1]
        self.assertEqual(prompt.count('[Observation/o1]'), 1)
        self.assertIn('"omitted_results": 1', prompt)
        self.assertNotIn('secret', prompt)
        event = self.w.events(second,0)['events'][0]
        self.assertEqual(len(event['carried_observations']), 1)
        self.assertTrue(event['carried_observations'][0].startswith(first + '/'))
        self.assertEqual(event['omitted_results'], 1)
        self.assertEqual(event['carried_partial_pages'], 1)
        self.assertIn('"partial_page": true', prompt)
        other = self.ask('Independent')
        self.ask('Different branch', other)
        self.assertNotIn('[Observation/o1]', self.prompts[-1])
        self.assertEqual(self.w.profile.skills[0].name, 'clinical_consultation')

    def test_reject_wrong_chart_snapshot_or_incomplete_parent(self):
        first = self.ask('Question')
        for key, value in [('case_id','other'),('digest','other'),('result',{'status':'failed'})]:
            with patch.dict(self.w.runs[first],{key:value}), self.assertRaises(ValueError):
                self.ask('Follow-up',first)
        with self.assertRaises(ValueError):
            self.ask('Follow-up','unknown')

    def test_provider_switch_and_stale_tab(self):
        first = self.ask('Question')
        local = 'medgemma-2-e4b-bf16'
        with patch('clinical_sim.medgemma.check_identity',side_effect=OSError), self.assertRaises(ValueError):
            self.w.select_model(local)
        self.assertEqual(self.w.config.model,'gpt-6-luna')
        with patch('clinical_sim.medgemma.check_identity'):
            self.w.select_model(local)
        self.assertFalse(self.w.config.api_key)
        self.assertNotIn('synthetic-only',json.dumps(self.w.status()))
        with self.assertRaises(ValueError):
            self.ask('Stale tab')
        with self.assertRaises(ValueError):
            self.w.start('agent','Other provider',expected_model=local,parent=first)
        self.w.select_model('gpt-6-luna')
        self.assertTrue(self.w.config.api_key)
        self.w.active = 'running'
        with self.assertRaises(ValueError):
            self.w.select_model(local)
