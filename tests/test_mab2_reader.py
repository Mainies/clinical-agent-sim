"""Saved GB10 review uses only local manifests and completed log lines."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clinical_sim.mab2 import main
from clinical_sim.mab2_reader import collect


def fixture(root):
    directory = root / 'runs/mab2/example'
    schema = dict(type='object', properties={'patient':dict(type='string')})
    for arm in ('direct', 'mcp', 'mcp-flat'):
        path = directory / arm
        path.mkdir(parents=True)
        manifest = dict(arm=arm, model='fixture', tasks=['task6_example'],
                        tools=[dict(function=dict(name='search', parameters=schema))])
        (path / 'manifest.json').write_text(json.dumps(manifest))
        call = dict(id='a', function=dict(name='search', arguments='{"patient":"example"}'))
        bad = dict(id='b', function=dict(name='search', arguments='{"patient":7}'))
        messages = [dict(role='user', content='Which record? </script>'),
                    dict(role='assistant', tool_calls=[call]),
                    dict(role='tool', tool_call_id='a', content='Recorded observation')]
        row = dict(id='task6_example', messages=messages, score=True, status='graded',
                   trace=[dict(type='finish', value=['example'])],
                   http=[dict(stage='grader', url='private-grader-path')])
        if arm == 'mcp-flat':
            messages.append(dict(role='assistant', tool_calls=[call,bad]))
            row.update(status='missing_or_multiple_calls', score=False, trace=[])
        if arm == 'mcp':
            row.update(status='unscored', score=None, error='TimeoutError', trace=[])
        (path / 'episodes.jsonl').write_text(json.dumps(row)+'\n{"partial":')
    return directory


class ReaderTests(unittest.TestCase):
    def test_comparison_preserves_outcomes_and_rejected_proposals(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = fixture(Path(tmp))
            data = collect(sorted(directory.iterdir()))
            self.assertEqual(len(data['warnings']), 3)
            arms = data['rows'][0]['arms']
            self.assertEqual(arms['direct']['answer'], [['example']])
            self.assertIsNone(arms['mcp']['score'])
            self.assertEqual(arms['mcp-flat']['outcome'], 'Batch rejected')
            first, batch = arms['mcp-flat']['turns']
            self.assertEqual(first['calls'][0]['output'], 'Recorded observation')
            self.assertFalse(any(c['returned'] for c in batch['calls']))
            self.assertEqual(batch['calls'][0]['repeat'], '1.1')
            self.assertIn('failed type', batch['calls'][1]['issues'])

    def test_cli_writes_private_standalone_file_without_grader_traffic(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = fixture(Path(tmp))
            with patch('sys.argv', ['mab2','--root',tmp,'review','--open']), patch('webbrowser.open') as browser:
                main()
            report, = directory.glob('*.private.html')
            browser.assert_called_once_with(report.resolve().as_uri())
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
            html = report.read_text()
            self.assertEqual(html.count('</script>'), 3)
            self.assertNotIn('private-grader-path', html)
            self.assertIn('Recorded observation', html)
            self.assertIn('Batch rejected', html)
