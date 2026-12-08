"""Offline review invariants. All inputs are synthetic."""
import json
from pathlib import Path
import tempfile
import unittest

from clinical_sim.benchmark_reader import html, trace


class ReaderTests(unittest.TestCase):
    def test_source_text_cannot_end_the_data_element(self):
        value = [{'question': '</script><script>bad()</script> & β'}]
        document = html(value)
        self.assertEqual(document.count('</script>'), 3)
        payload = document.split('id="data">')[1].split('</script>')[0]
        self.assertEqual(json.loads(payload), value)

    def test_coverage_requires_a_returned_request(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'run').mkdir()
            events = [
                dict(kind='started', question='Q', scope={}, snapshot_sha256='s',
                     initial_records=[], model={'model':'fixture'}),
                dict(kind='tool_attempt', action=1, name='search', raw_arguments='{}'),
                dict(kind='observation', action=1, withheld=False, represented=[dict(reference='a')]),
                dict(kind='model_response', call=2, observation_actions=[1]),
                dict(kind='tool_attempt', action=2, name='search', raw_arguments='{}'),
                dict(kind='observation', action=2, withheld=False, represented=[dict(reference='b')]),
                dict(kind='finished', result=dict(run_id='run', status='completed', stop_reason='done')),
            ]
            (root / 'run/trace.jsonl').write_text('\n'.join(map(json.dumps, events)))
            report = dict(run='run', manifest_sha256='release', item='id', status='completed',
                          evidence={'inventory_represented':1})
            item = dict(id='id', question='Q', reference={'inventory':['a','b']})
            args = (root, report, item, dict(snapshot_sha256='s', scope={}), 'release')
            self.assertEqual(trace(*args)['seen'], ['a'])
            report['evidence']['inventory_represented'] = 2
            with self.assertRaisesRegex(ValueError, 'coverage'):
                trace(*args)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                trace(*args[:-1], 'another release')
