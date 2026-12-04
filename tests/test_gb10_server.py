"""Exercise GB10 replacement without a GPU, Docker daemon or patient records."""
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from scripts import gb10_server as server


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
        opener.open.return_value=io.BytesIO(b'{"data":[{"id":"model"}]}')
        with patch.object(server,'docker',side_effect=docker) as cli, patch.object(server.socket,'socket'), patch.object(server,'build_opener',return_value=opener):
            server.serve(self.repo,self.root,'model')
        stops=[c.args for c in cli.call_args_list if c.args[0] in ('stop','rm')]
        self.assertEqual(stops,[('stop','--time','30','old'),('rm','stale')])
        opener.open.assert_called_once_with('http://127.0.0.1:8000/v1/models',timeout=3)

    def test_incomplete_checkpoint_preserves_old_service(self):
        (self.weights/'model.safetensors.index.json').write_text('{"weight_map":{"w":"missing.safetensors"}}')
        with patch.object(server,'docker') as cli, self.assertRaisesRegex(ValueError,'missing or empty'):
            server.serve(self.repo,self.root,'model')
        cli.assert_not_called()
