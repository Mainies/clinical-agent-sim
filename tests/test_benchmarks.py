import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from clinical_sim import benchmarks as b, medgemma as m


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
