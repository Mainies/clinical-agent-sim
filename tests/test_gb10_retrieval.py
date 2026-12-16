"""Test the GB10 driver without Docker, weights, external datasets or provider calls."""
from argparse import Namespace
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from clinical_sim.evidence import fingerprint
from clinical_sim.graph_runner import FINAL
from scripts import gb10_retrieval as runner
from scripts.study1_retrieval import PageReader


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.name = runner.MODELS['e4b']
        self.model = runner.local_model(self.name)
        self.source = dict(messages=[FINAL], coverage='count', ordered='count + order')
        self.job = runner.fixed.schedule([0], 1)[0]
        self.plan = dict(models={'e4b': dict(id=self.name)}, context=65536, max_new_tokens=8192,
                         live=[], fixed=[self.job])
        self.path = runner.fixed_path(self.folder, 'e4b', self.job)

    def test_pairing_and_counterbalance(self):
        plan = runner.design(False)
        self.assertEqual(len(plan['live']), 30)
        self.assertEqual(len(plan['fixed']), 180)
        self.assertEqual(len({json.dumps(r) for r in plan['fixed']}), 180)
        self.assertEqual(plan, runner.design(False))
        for a, b in zip(plan['fixed'][::2], plan['fixed'][1::2], strict=True):
            self.assertEqual({**a, 'arm': b['arm']}, b)
            self.assertNotEqual(a['arm'], b['arm'])
        for chart in plan['charts']:
            first = [j['arm'] for j in plan['fixed'][::2] if j['chart'] == chart and j['contrast'] == 0]
            self.assertEqual(first.count('baseline'), 5)

    def test_fixed_only_changes_last_instruction_without_tools(self):
        for arm, hint in [('ordered', '\ncount + order'), ('coverage', '\ncount'), ('baseline', '')]:
            body = runner.fixed.request(self.model, self.source, arm)
            self.assertNotIn('tools', body)
            self.assertEqual(body['messages'][-1]['content'], FINAL['content'] + hint)
            self.assertEqual(body['max_tokens'], 8192)
            self.assertFalse(body['chat_template_kwargs']['enable_thinking'])

    def test_old_fixed_requests_replay_only_under_their_original_plan(self):
        body = dict(runner.fixed.request(self.model, self.source, self.job['arm']), max_tokens=1024)
        response = dict(model=self.name, choices=[dict(finish_reason='length')])
        runner.save(self.path, dict(job=self.job, response=response, request_sha256=fingerprint(body)))
        old = self.plan.copy()
        del old['max_new_tokens']
        _, rows = runner.collect(self.folder, old, {0: self.source})
        self.assertEqual(rows[0]['status'], 'budget_exhausted')
        with self.assertRaisesRegex(ValueError, 'Unexpected fixed'):
            runner.collect(self.folder, self.plan, {0: self.source})

    def test_terminal_stops_retained_on_resume_and_request_hash_verified(self):
        body = runner.fixed.request(self.model, self.source, self.job['arm'])
        for choice, status in [({'finish_reason': 'length'}, 'budget_exhausted'),
                               ({'message': {}}, 'invalid_model_response')]:
            record = dict(job=self.job, response=dict(model=self.name, choices=[choice]),
                          request_sha256=fingerprint(body))
            runner.save(self.path, record)
            launch = Mock()
            runner.execute(self.folder, self.plan, {0: self.source}, None, launch)
            launch.assert_not_called()
            _, rows = runner.collect(self.folder, self.plan, {0: self.source})
            self.assertEqual(rows[0]['status'], status)
        runner.save(self.path, dict(record, request_sha256='changed'))
        with self.assertRaisesRegex(ValueError, 'Unexpected fixed'):
            runner.collect(self.folder, self.plan, {0: self.source})

    def test_failed_transport_is_reported_separately_even_after_resume(self):
        self.plan.update(trial='test', charts=[0], inputs={'0': fingerprint(self.source)})
        self.plan['models']['e4b']['revision'] = 'fixture'
        runner.save(self.folder/'inputs/0.json', self.source)
        good = dict(model=self.name, choices=[dict(finish_reason='stop', message=dict(content='fixture'))])
        with patch.object(type(self.model), 'complete', side_effect=[runner.InfrastructureError('offline'), good]) as post:
            with self.assertRaises(runner.InfrastructureError):
                runner.execute(self.folder, self.plan, {0: self.source}, None, Mock())
            runner.report(self.folder, self.plan)
            self.assertIn('0/1 recorded', (self.folder/'report.md').read_text())
            for _ in range(2):
                runner.execute(self.folder, self.plan, {0: self.source}, None, Mock())
            self.assertEqual(post.call_count, 2)
        runner.report(self.folder, self.plan)
        text = (self.folder/'report.md').read_text()
        self.assertIn('1/1 recorded', text)
        self.assertIn('8,192 new tokens per model call', text)
        self.assertIn('Infrastructure failures', text)
        self.assertIn('.failed)', text)

    def test_ambiguous_interruption_stops_resume(self):
        self.path.parent.mkdir(parents=True)
        self.path.with_suffix('.pending').touch()
        with self.assertRaisesRegex(ValueError, 'Unresolved'):
            runner.execute(self.folder, self.plan, {0: self.source}, None, Mock())

    @unittest.skipUnless(os.getenv('STUDY1_LIVE_HAPI') == '1', 'opt-in local JVM and loopback')
    def test_pilot_with_real_hapi_stdio_and_loopback_model_stub(self):
        launches = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert self.path == '/v1/chat/completions' and body['model'] == launches[-1]
                assert body['max_tokens'] == 8192
                assert not body['chat_template_kwargs']['enable_thinking'] and not self.headers.get('Authorization')
                if body.get('tools'):
                    result = PageReader(False, 10).complete(body, 10)
                else:
                    result = dict(choices=[dict(message=dict(content='Fixture only'))])
                choice = result['choices'][0]
                choice['finish_reason'] = 'tool_calls' if choice['message'].get('tool_calls') else 'stop'
                result.update(model=body['model'], usage=dict(prompt_tokens=100, completion_tokens=10))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        @contextmanager
        def service(root):
            def launch(repo, name, *, context):
                self.assertEqual(context, 65536)
                launches.append(name)
            yield launch

        root = self.folder
        folder = root/'runs/retrieval/test'
        (root/'.gb10').mkdir()
        (root/'.gb10/vllm.image').write_text('fixture')
        paths = {model: root/size for size, model in runner.MODELS.items()}
        with HTTPServer(('127.0.0.1', 0), Handler) as stub:
            thread = Thread(target=stub.serve_forever, daemon=True)
            thread.start()
            try:
                local = runner.local_model
                with patch.object(runner, 'managed_service', service), patch.object(runner, 'preflight', return_value=paths), \
                        patch.object(runner, 'local_model', lambda name: local(name, stub.server_port)):
                    runner.run(root, folder, Namespace(command='run', size='both', pilot=True))
                    self.assertEqual(launches, list(runner.MODELS.values()))
                    plan = runner.load(folder/'plan.json')
                    self.assertEqual(plan['max_new_tokens'], 8192)
                    sources = runner.inputs(folder, plan)
                    runner.execute(folder, plan, sources, None, self.fail)
                    live, answers = runner.collect(folder, plan, sources)
                    self.assertEqual((len(live), len(answers)), (30, 24))
                    self.assertEqual({r['status'] for r in live + answers}, {'completed'})
                    self.assertTrue((folder/'report.md').is_file())
            finally:
                stub.shutdown()
                thread.join()
