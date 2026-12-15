"""Exercise GB10 replacement without a GPU, Docker daemon or patient records."""
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from scripts import gb10_server as server

LARGE = server.MODELS['26b']
SMALL = server.MODELS['e4b']


def model_list(model, context):
    return io.BytesIO(json.dumps({'data': [{'id': model, 'max_model_len': context}]}).encode())


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root/'clinical-agent-sim'
        script = self.repo/'scripts/serve_medgemma.sh'
        script.parent.mkdir(parents=True)
        script.touch()
        state = self.root/'.gb10'
        state.mkdir()
        rev = 'f'*40
        (state/'model.ready').write_text(rev)
        (state/'model.revision').write_text(rev)
        (state/'vllm.image').write_text('image')
        self.weights = self.root/'models'/rev
        self.weights.mkdir(parents=True)
        (self.weights/'config.json').write_text('{"model_type":"fixture"}')
        (self.weights/'model.safetensors').write_bytes(b'test')
        self.old = dict(Id='old', Name='/dreamy_hawking',
                        Config=dict(Entrypoint=['bash'], Cmd=['/serve.sh','/weights']),
                        State=dict(Running=True), HostConfig=dict(NetworkMode='host',AutoRemove=True),
                        Mounts=[dict(Type='bind',Destination='/weights',Source=str(self.weights),RW=False),
                                dict(Type='bind',Destination='/serve.sh',Source=str(script),RW=False)])

    def test_legacy_and_scope(self):
        self.assertTrue(server.owned(self.old,self.repo,self.root))
        for change in (lambda i: i['Config'].update(Labels={'clinical-agent-sim.gb10.checkout':'/different'}),
                       lambda i: i['Mounts'][1].update(Source='/someone/serve.sh'),
                       lambda i: i['Mounts'][0].update(RW=True),
                       lambda i: i['Config'].update(Cmd=['sleep','infinity'])):
            item=deepcopy(self.old)
            change(item)
            self.assertFalse(server.owned(item,self.repo,self.root))

    def test_bridge_replacement_requires_checkout_label(self):
        self.old['HostConfig']['NetworkMode'] = 'bridge'
        self.assertFalse(server.owned(self.old, self.repo, self.root))
        self.old['Config']['Labels'] = {'clinical-agent-sim.gb10.checkout': str(self.repo)}
        self.assertTrue(server.owned(self.old, self.repo, self.root))

    def test_replace_then_confirm_ready(self):
        other=deepcopy(self.old)
        other.update(Id='other', Name='/unrelated',Mounts=[])
        stopped=deepcopy(self.old)
        stopped.update(Id='stale',Name='/previous')
        stopped['State']['Running']=stopped['HostConfig']['AutoRemove']=False
        def docker(*args):
            if args[0]=='ps': return 'old other stale'
            if args[:2]==('container','inspect'):
                return json.dumps([{'old':self.old,'other':other,'stale':stopped}[args[-1]]])
            if args[0]=='inspect': return 'true'
            if args[0]=='run': return 'new'
            return ''
        opener=MagicMock()
        opener.open.return_value = model_list(LARGE, None)
        with patch.object(server,'docker',side_effect=docker) as cli, patch.object(server.socket,'socket'), patch.object(server,'build_opener',return_value=opener):
            server.serve(self.repo, self.root, LARGE)
        stops=[c.args for c in cli.call_args_list if c.args[0] in ('stop','rm')]
        self.assertEqual(stops,[('stop','--time','30','old'),('rm','stale')])
        run = next(c.args for c in cli.call_args_list if c.args[0] == 'run')
        self.assertEqual(run[run.index('--network') + 1], 'bridge')
        self.assertEqual(run[run.index('--publish') + 1], '127.0.0.1:8000:8000')
        self.assertIn('MEDGEMMA_BIND=0.0.0.0', run)
        opener.open.assert_called_once_with('http://127.0.0.1:8000/v1/models',timeout=3)

    def test_internal_success_does_not_count_as_host_readiness(self):
        opener = MagicMock()
        opener.open.side_effect = ConnectionRefusedError()
        with (patch.object(server, 'docker', side_effect=['image', '', 'new', 'true', 'true']),
              patch.object(server.socket, 'socket'),
              patch.object(server, 'build_opener', return_value=opener),
              patch.object(server, 'ready_inside', return_value=True),
              patch.object(server.time, 'sleep'),
              patch.object(server.time, 'monotonic', side_effect=range(0, 1000, 20)),
              self.assertRaisesRegex(ValueError, 'unreachable from this shell')):
            server.serve(self.repo, self.root, LARGE)

    def test_incomplete_checkpoint_preserves_old_service(self):
        (self.weights/'model.safetensors.index.json').write_text('{"weight_map":{"w":"missing.safetensors"}}')
        with patch.object(server,'docker') as cli, self.assertRaisesRegex(ValueError,'missing or empty'):
            server.serve(self.repo, self.root, LARGE)
        cli.assert_not_called()

    def test_managed_sequence_routes_correct_snapshot_and_model(self):
        revision = 'a' * 40
        small = self.root / 'models' / revision
        small.mkdir()
        (small / 'config.json').write_text('{}')
        (small / 'model.safetensors').write_bytes(b'e4b')
        for suffix in ('revision', 'ready'):
            (self.root / '.gb10' / f'seal-e4b.{suffix}').write_text(revision)
        self.assertEqual(server.preflight(self.root), {SMALL: small, LARGE: self.weights})
        opener = MagicMock()
        opener.open.side_effect = [model_list(SMALL, 65536), model_list(LARGE, 65536)]
        with (patch.object(server, 'docker', side_effect=['image', '', 'new', 'true'] * 2) as cli,
              patch.object(server.socket, 'socket'),
              patch.object(server, 'build_opener', return_value=opener),
              server.managed_service(self.root) as launch):
            launch(self.repo, SMALL)
            launch(self.repo, LARGE)
        runs = [c.args for c in cli.call_args_list if c.args[0] == 'run']
        self.assertEqual(len(runs), 2)
        for args, model, weights in zip(runs, (SMALL, LARGE), (small, self.weights)):
            self.assertIn(f'MEDGEMMA_SERVED_MODEL={model}', args)
            self.assertIn(f'{weights}:/weights:ro', args)
            self.assertIn('MEDGEMMA_CONTEXT=65536', args)

    def test_preflight_rejects_missing_stale_or_duplicate_snapshots_before_docker(self):
        state = self.root / '.gb10'
        with patch.object(server, 'docker') as cli:
            with self.assertRaisesRegex(ValueError, 'seal-e4b.ready'):
                server.preflight(self.root, [LARGE, SMALL])
            (state / 'seal-e4b.ready').write_text(self.weights.name)
            (state / 'seal-e4b.revision').write_text('a' * 40)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                server.preflight(self.root)
            (state / 'seal-e4b.revision').write_text(self.weights.name)
            with self.assertRaisesRegex(ValueError, 'distinct checkpoint'):
                server.preflight(self.root)
        cli.assert_not_called()

    def test_managed_session_reserves_both_locks_for_the_entire_experiment(self):
        with server.managed_service(self.root) as launch:
            with self.assertRaisesRegex(ValueError, 'server-sweep.lock'):
                with server.managed_service(self.root):
                    self.fail('Unexpected concurrent study')
            with self.assertRaisesRegex(ValueError, 'serve.lock'):
                server.serve(self.repo, self.root, LARGE)
        with self.assertRaisesRegex(ValueError, 'expired'):
            launch(self.repo, LARGE)
        with server.managed_service(self.root):
            pass

    def test_wrong_model_or_context_never_counts_as_ready(self):
        for model, context in ((SMALL, 65536), (LARGE, 16384)):
            opener = MagicMock()
            opener.open.return_value = model_list(model, context)
            with (self.subTest(model=model, context=context),
                  patch.object(server, 'docker', return_value='true'),
                  patch.object(server, 'build_opener', return_value=opener),
                  self.assertRaisesRegex(ValueError, 'API advertised')):
                server._wait_ready('new', 'test', LARGE, 65536)

    def test_managed_study_requires_context_reported_by_server(self):
        opener = MagicMock()
        opener.open.return_value = model_list(LARGE, None)
        with (patch.object(server, 'docker', side_effect=['image', '', 'new', 'true']),
              patch.object(server.socket, 'socket'),
              patch.object(server, 'build_opener', return_value=opener),
              server.managed_service(self.root) as launch,
              self.assertRaisesRegex(ValueError, 'max_model_len=None')):
            launch(self.repo, LARGE)

    def test_container_script_forwards_e4b_and_preserves_decoding_defaults(self):
        shim = self.root / 'vllm'
        shim.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        shim.chmod(0o700)
        script = Path(server.__file__).with_name('serve_medgemma.sh')
        env = dict(os.environ, PATH=str(self.root), MEDGEMMA_SERVED_MODEL=SMALL,
                   MEDGEMMA_CONTEXT='65536')
        args = subprocess.check_output(['/bin/bash', script, self.weights], env=env, text=True).splitlines()
        self.assertEqual(args[args.index('--served-model-name') + 1], SMALL)
        self.assertEqual(args[args.index('--max-model-len') + 1], '65536')
        self.assertEqual(args[args.index('--dtype') + 1], 'bfloat16')
        kwargs = json.loads(args[args.index('--default-chat-template-kwargs') + 1])
        self.assertIs(kwargs['enable_thinking'], False)
