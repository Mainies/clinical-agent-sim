"""Synthetic tool loop with in-memory MCP and scripted local model responses."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from clinical_sim import gemma_output
from clinical_sim.fhir_access import InfrastructureError
from clinical_sim.mcp_client import chart_session
from scripts import gb10_retrieval_trial as trial
from scripts.gb10_retrieval_fixed import status as fixed_status
from scripts.study1_retrieval import PageReader


BASE = 'http://127.0.0.1:8099/fhir'


class LocalModelTests(unittest.TestCase):
    def test_loopback_only_non_thinking_and_exact_response_model(self):
        for model_id in gemma_output.VLLM_MODELS:
            model = trial.local_model(model_id, 8001)
            payload = model.prepare(dict(model=model_id, messages=[], max_tokens=8192))
            self.assertEqual(payload['chat_template_kwargs'], {'enable_thinking': False})
            self.assertEqual(payload['temperature'], 0)
            self.assertNotIn('reasoning_effort', payload)
            with patch.object(trial.http.client, 'HTTPConnection') as connect:
                response = connect.return_value.getresponse.return_value
                response.status = 200
                choice = dict(message=dict(content='done<turn|>', reasoning='internal'), finish_reason='stop')
                response.read.return_value = json.dumps(dict(model=model_id, choices=[choice])).encode()
                result = model.complete(payload, timeout=10)
                connect.assert_called_once_with('127.0.0.1', 8001, timeout=10)
                self.assertEqual(result['choices'][0]['message'], {'content': 'done'})
                response.read.return_value = b'{"model":"other"}'
                with self.assertRaises(InfrastructureError):
                    model.complete(payload, timeout=10)
                response.status = 302
                with self.assertRaisesRegex(InfrastructureError, 'HTTP 302'):
                    model.complete(payload, timeout=10)

    def test_invalid_settings_rejected_before_connection(self):
        with self.assertRaises(ValueError):
            trial.local_model('hosted')
        with self.assertRaises(ValueError):
            trial.local_model(gemma_output.MODEL, '8000@example.org')
        model = trial.local_model(gemma_output.MODEL)
        with self.assertRaises(ValueError):
            trial.run_cell(None, 0, 'baseline', model, 'https://example.org/fhir')
        with self.assertRaises(ValueError):
            model.complete(dict(model=gemma_output.MODEL, chat_template_kwargs={'enable_thinking': True}), 1)


class TrialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cell(self, arm, chart=4, script=None, wire=None, max_new_tokens=trial.MAX_NEW_TOKENS):
        model = trial.local_model(gemma_output.MODEL)
        script = script or PageReader(False, 10).complete

        def complete(payload, timeout):
            response = script(payload, timeout)
            for choice in response['choices']:
                choice.setdefault('finish_reason', 'tool_calls' if choice['message'].get('tool_calls') else 'stop')
            return dict(response, model=model.config.model, usage=dict(prompt_tokens=100, completion_tokens=10))

        def memory_session(access, log, actions, wall, transport, registry):
            self.assertEqual(transport, 'stdio')
            access.transport = lambda url, timeout: (
                200, dict(access.expected[url.removeprefix(access.base+'/')], meta={'versionId': '1'}))
            return chart_session(access, log, actions, wall, 'inprocess', registry=registry)

        def engine(*args):
            instance = original(*args)
            instance.session = memory_session
            return instance

        original = trial._engine
        with patch.object(trial, '_engine', engine):
            if wire is not None:
                with patch.object(trial.http.client, 'HTTPConnection') as connect:
                    response = connect.return_value.getresponse.return_value
                    response.status = 200
                    response.read.return_value = wire
                    row = trial.run_cell(self.root/arm, chart, arm, model, BASE, max_new_tokens=max_new_tokens)
                    connect.return_value.request.assert_called_once()
                    return row
            with patch.object(model, 'complete', complete):
                return trial.run_cell(self.root/arm, chart, arm, model, BASE, max_new_tokens=max_new_tokens)

    def test_old_live_trace_replays_only_with_the_original_limits(self):
        row = self.cell('baseline', max_new_tokens=None)
        directory = self.root/row['trace']
        events = [json.loads(line) for line in (directory/'trace.jsonl').read_text().splitlines()]
        requests = [e for e in events if e['kind'] == 'model_request']
        self.assertEqual({(e['final'], e['payload']['max_tokens']) for e in requests},
                         {(False, 512), (True, 1024)})
        with self.assertRaisesRegex(ValueError, 'profile'):
            trial.measure(directory, 4, 'baseline', gemma_output.MODEL)

    def test_null_calls_and_malformed_completions_match_fixed_without_retry(self):
        text = dict(content='No match.', tool_calls=None)
        invalid = 'invalid_model_response'
        for choices, expected in (
                ([dict(message=text, finish_reason='stop')], 'completed'),
                ([dict(message=text, finish_reason='length')], 'budget_exhausted'),
                ([dict(message=text, finish_reason='tool_calls')], invalid),
                ([dict(message=text)], invalid),
                ([dict(message=dict(content='No match.', tool_calls={}), finish_reason='stop')], invalid),
                ([dict(message='bad', finish_reason='stop')], invalid),
                ([None], invalid), (None, invalid), ([], invalid), ([{}, {}], invalid)):
            with self.subTest(choices=choices):
                raw = json.dumps(dict(model=gemma_output.MODEL, choices=choices)).encode()
                row = self.cell('baseline', wire=raw)
                self.assertEqual((row['status'], row['calls']), (expected, 1))
                events = (self.root/row['trace']/'trace.jsonl').read_text().splitlines()
                reply, = [e['response'] for e in map(json.loads, events) if e['kind'] == 'model_response']
                self.assertEqual(fixed_status(reply), expected)
                self.assertEqual(reply['gemma_parser']['wire_sha256'], hashlib.sha256(raw).hexdigest())

    def test_arms_replay_on_same_chart_with_different_interventions(self):
        rows = [self.cell(arm) for arm in trial.ARMS]
        baseline, coverage, ordered, adaptive, fixed = rows
        self.assertEqual(len({r['opening'] for r in rows[:-1]}), 1)
        self.assertNotEqual(fixed['opening'], baseline['opening'])
        self.assertEqual(len({r['snapshot'] for r in rows}), 1)
        self.assertEqual([r['actions'] for r in rows], [8, 8, 8, 10, 10])
        self.assertEqual([r['supported'] for r in rows], [False, False, False, True, True])
        self.assertEqual([r['notice'] for r in rows], [False, True, True, False, False])
        self.assertEqual([r['ordered'] for r in rows], [False, False, True, False, False])
        self.assertEqual([r['extended'] for r in rows], [False, False, False, True, False])
        self.assertEqual((adaptive['covered'], adaptive['required'], adaptive['opened']), (81, 81, True))
        self.assertEqual((coverage['covered'], coverage['input_tokens'], coverage['output_tokens']), (80, 900, 90))
        directory = self.root/ordered['trace']
        self.assertEqual(trial.measure(directory, 4, 'ordered', gemma_output.MODEL), ordered)
        for chart, arm in ((5, 'ordered'), (4, 'coverage')):
            with self.assertRaises(ValueError):
                trial.measure(directory, chart, arm, gemma_output.MODEL)
        events = [json.loads(line) for line in (directory/'trace.jsonl').read_text().splitlines()]
        requests = [e for e in events if e['kind'] == 'model_request']
        self.assertEqual({(e['final'], e['payload']['max_tokens']) for e in requests},
                         {(False, 8192), (True, 8192)})
        self.assertIn('strictly later', trial.notice_for(events, ordered=True))
        pages = [event for event in events if event['kind'] == 'tool_result']
        pages[-1]['result']['view']['tie_after'] = True
        self.assertEqual(trial.notice_for(events, True), trial.notice_for(events))
        pages[-1]['result']['view']['tie_after'] = False
        events.append(dict(kind='observation', action=8, masked_actions=[1], withheld=False))
        notice = trial.notice_for(events, True)
        self.assertIn('70 of 81', notice)
        self.assertNotIn('strictly later', notice)

    def test_answer_does_not_imply_evidence_or_exposure_to_notice(self):
        def confident(payload, timeout):
            return dict(choices=[dict(message=dict(content='No match.'))])
        row = self.cell('ordered', chart=5, script=confident)
        self.assertEqual((row['status'], row['covered'], row['supported']), ('completed', 0, False))
        self.assertFalse(row['notice'])
        self.assertFalse(row['ordered'])

    def test_failures_are_unscored(self):
        def truncated(payload, timeout):
            return dict(choices=[dict(message=dict(content='partial'), finish_reason='length')])
        row = self.cell('adaptive', script=truncated)
        self.assertEqual((row['status'], row['supported']), ('budget_exhausted', None))

        def failed(payload, timeout):
            raise InfrastructureError('Unavailable')
        row = self.cell('coverage', script=failed)
        self.assertEqual((row['status'], row['supported'], row['input_tokens']),
                         ('infrastructure_failure', None, None))
