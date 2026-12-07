import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from clinical_sim import benchmarks as b, medgemma as m
from clinical_sim.fhir_access import InfrastructureError


def response(reason, **message):
    return dict(model=m.MODEL, choices=[dict(finish_reason=reason, message=message)])


CALL = dict(id='abc', type='function', function=dict(name='lookup', arguments='{"key":"demo"}'))


class Benchmarks(unittest.TestCase):
    @patch.dict(os.environ, OPENAI_API_KEY='hosted', CLINICAL_MODEL_BASE_URL='https://example.com')
    def test_connection(self):
        cfg = m.config()
        cfg.validate()
        self.assertEqual(cfg.api_key, '')
        self.assertEqual(cfg.base_url, 'http://127.0.0.1:8000/v1')
        self.assertEqual(cfg.api_style, 'chat_completions')

    @patch.object(m, 'check_identity')
    @patch.object(m.ChatModel, 'complete')
    def test_round_trip(self, complete, identity):
        complete.side_effect = [response('tool_calls', tool_calls=[CALL]), response('stop', content='violet-731')]
        m.probe()
        identity.assert_called_once()
        final = complete.call_args.args[0]
        for request in complete.call_args_list:
            self.assertEqual(request.args[0]['chat_template_kwargs'], {'enable_thinking': False})
        self.assertNotIn('tools', final)
        self.assertEqual(final['messages'][-1]['tool_call_id'], 'abc')

    @patch.object(m, 'check_identity')
    @patch.object(m.ChatModel, 'complete')
    def test_invalid_outputs(self, complete, identity):
        for bad in [response('tool_calls', tool_calls=[CALL, CALL]), response('length', tool_calls=[CALL]),
                    response('stop', content='lookup(demo)'), dict(model='wrong', choices=[])]:
            complete.return_value = bad
            with self.assertRaises(ValueError):
                m.probe()

    @patch.object(m, 'check_identity')
    @patch.object(m.ChatModel, 'complete')
    def test_separate_local_model(self, complete, identity):
        from dataclasses import replace
        local = replace(m.config(), model='medgemma-2-e4b-bf16', base_url='http://127.0.0.1:8014/v1')
        complete.return_value = dict(response('stop', content='violet-731'), model=local.model)
        m.probe(connection=local, tools=False)
        identity.assert_called_once_with(local)
        self.assertNotIn('chat_template_kwargs', complete.call_args.args[0])
        self.assertEqual(complete.call_args.args[0]['model'], local.model)
        self.assertNotEqual(m.config().model, local.model)

    @patch.object(m, 'check_identity')
    @patch('urllib.request.build_opener')
    def test_gemma_wire_round_trip(self, build, identity):
        def wire(reason, **message):
            return io.BytesIO(json.dumps(response(reason, **message)).encode())
        for content in ('violet-731', '<|channel>thought\n<channel|>violet-731<turn|>',
                        '<|channel>thought\nnot the answer<channel|>violet-731<eos>',
                        'thought\nviolet-731'):
            build.return_value.open.side_effect = [
                wire('tool_calls', content='<|channel>thought\n<channel|>', tool_calls=[CALL]),
                wire('stop', content=content)]
            m.probe()
            sent = json.loads(build.return_value.open.call_args.args[0].data)
            self.assertFalse(sent['skip_special_tokens'])
            self.assertFalse(sent['chat_template_kwargs']['enable_thinking'])
            self.assertEqual(sent['messages'][-2]['content'], '')
            self.assertEqual(sent['messages'][-2]['tool_calls'], [CALL])

    @patch.object(m, 'check_identity')
    @patch('urllib.request.build_opener')
    def test_no_answer_inside_thought_can_pass(self, build, identity):
        for content, error in [('<|channel>thought\nviolet-731', InfrastructureError),
                               ('<|channel>thought\nviolet-731<channel|>', ValueError),
                               ('<|channel>thought\nviolet-731<channel|>wrong', ValueError)]:
            raw = response('stop', content=content)
            build.return_value.open.return_value = io.BytesIO(json.dumps(raw).encode())
            with self.assertRaises(error):
                m.probe(tools=False)

    @patch('urllib.request.build_opener')
    def test_gemma_preserves_usage_and_only_returns_answer(self, build):
        raw = response('stop', content='final', reasoning='private', reasoning_content='private')
        raw['usage'] = {'completion_tokens': 10}
        build.return_value.open.return_value = io.BytesIO(json.dumps(raw).encode())
        client = m.ChatModel(m.config())
        result = client.complete(client.prepare({'messages': []}), timeout=1)
        self.assertEqual(result['usage'], raw['usage'])
        self.assertEqual(result['choices'][0]['message'], {'content':'final'})
        self.assertEqual(len(result['gemma_parser']['wire_sha256']), 64)

    def test_probe_reports_strict_failure_cause(self):
        for reason, text, code in [('length', 'violet-731', 'TRUNCATED'),
                                   ('stop', None, 'EMPTY'),
                                   ('stop', '**violet-731**', 'EXTRA_TEXT'),
                                   ('stop', 'blue', 'WRONG_VALUE')]:
            choice = response(reason, content=text, reasoning='never print this')['choices'][0]
            with self.assertRaisesRegex(ValueError, 'AFTER_LOOKUP ' + code) as caught:
                m.check_reply(choice, 'violet-731', 'AFTER_LOOKUP')
            self.assertNotIn('never print this', str(caught.exception))

    @patch.object(m, 'probe', side_effect=[ValueError('TEXT WRONG_VALUE'), None])
    def test_probe_runs_both_checks_and_preserves_failure(self, probe):
        with patch('builtins.print') as out:
            self.assertEqual(b.main(['probe']), 1)
        self.assertEqual([c.kwargs['tools'] for c in probe.call_args_list], [False, True])
        self.assertIn('TEXT WRONG_VALUE', str(out.call_args_list))
        self.assertIn('tools-off answer passed', str(out.call_args_list))

    def test_native_interfaces(self):
        config = b.assignment(Path('/run'))
        params = config['definition']['agent']['medgemma2']['parameters']
        self.assertEqual(params['url'], m.BASE + '/chat/completions')
        self.assertEqual(params['body']['model'], m.MODEL)
        self.assertNotIn('Authorization', params['headers'])
        env = b.clinseek_env(Path('/manifest'), Path('/run'), '/python')
        self.assertEqual(env['BACKEND'], 'vllm')
        self.assertEqual(env['ENABLE_BROWSER'], '0')
        self.assertEqual(env['VLLM_BASE_URL'], m.BASE)

    def test_missing_inputs_stop_before_model(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'checkout', return_value=Path(tmp)), patch.object(m, 'probe') as probe:
            with self.assertRaises(ValueError):
                b.run(Path(tmp), 'clinseek', '/python', 'test')
            probe.assert_not_called()

    @patch.dict(os.environ, OPENAI_API_KEY='hosted', ENABLE_BROWSER='1')
    def test_failed_driver_unscored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = b.inputs(root, root, 'clinseek')[0]
            manifest.parent.mkdir(parents=True)
            manifest.write_text('[{"subject_id":1},{"subject_id":2}]')
            db = manifest.parents[1] / 'ehr_bench/database'
            db.mkdir(parents=True)
            (db / 'patient_1.db').touch()
            with patch.object(b, 'checkout', return_value=root), self.assertRaisesRegex(ValueError, 'Missing 1 required'):
                b.run(root, 'clinseek', '/python', 'test')
            with patch.object(b, 'checkout', return_value=root), patch.object(m, 'probe'), \
                    patch.object(b.socket, 'create_connection'), \
                    patch.object(b.subprocess, 'run', return_value=Mock(returncode=7)) as run:
                self.assertEqual(b.run(root, 'clinseek', '/python', 'test', limit=1), 7)
            env = run.call_args.kwargs['env']
            self.assertNotIn('OPENAI_API_KEY', env)
            self.assertEqual(json.loads(Path(env['DATA_PATH']).read_text()), [{'subject_id': 1}])
            self.assertEqual(env['ENABLE_BROWSER'], '0')
            record = json.loads(next(root.rglob('launch.json')).read_text())
            self.assertEqual(record['status'], 'driver_failed')
            self.assertIsNone(record['clinical_score'])
            self.assertNotIn('hosted', str(record))
