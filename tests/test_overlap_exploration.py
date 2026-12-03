import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('overlap', Path(__file__).resolve().parents[1] / 'scripts/explore_mimic_overlap.py')
overlap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlap)


class ExplorationTests(unittest.TestCase):
    def test_blind_pass_excludes_private_catalogue_and_discharge_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / 'M001'; case.mkdir()
            overlap.write(case/'visible.json', {'strict': {'complaint': 'Synthetic fever'}})
            overlap.write(case/'reference.private.json', {'discharge_codes': ['PRIVATE_CODE']})
            overlap.write(root/'nejm-catalog.private.json', [{'nejm_id': 'N001', 'diagnosis': 'PRIVATE_LABEL'}])
            overlap.write(root/'manifest.json', {'status':'prepared', 'max_model_calls':2,
                'max_input_bytes_per_call':10000, 'max_output_tokens_per_call':1536,
                'nejm_catalog_sha256':overlap.sha(root/'nejm-catalog.private.json'),
                'cases':[{'id':'M001','stratum':'synthetic','visible_sha256':overlap.sha(case/'visible.json')}]})
            requests=[]
            class Fake:
                def __init__(self, config): self.config=config
                def prepare(self, payload): return payload
                def complete(self, payload, timeout):
                    requests.append(payload)
                    result = {'syndromes': [], 'differential': [], 'task_suitability': {}} if len(requests)==1 else {'matches':[], 'no_clear_match':True}
                    return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result)}}], 'usage':{'total_tokens':10}}
            with patch.object(overlap,'ChatModel',Fake), patch.object(overlap,'read_key',return_value='SYNTHETIC_SECRET'), contextlib.redirect_stdout(io.StringIO()):
                overlap.run(root,root/'.env')
            self.assertNotIn('PRIVATE_',json.dumps(requests[0]))
            self.assertIn('PRIVATE_CODE',json.dumps(requests[1]))
            self.assertIn('PRIVATE_LABEL',json.dumps(requests[1]))
            manifest=json.loads((root/'manifest.json').read_text())
            self.assertEqual(manifest['reviewed'],1)
            self.assertEqual(manifest['calls_attempted'],2)
            self.assertNotIn('SYNTHETIC_SECRET',json.dumps(manifest))
            with self.assertRaises(ValueError): overlap.run(root,root/'.env')
