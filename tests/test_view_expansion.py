"""Release selection and answer anchors, using only invented source values."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.view_eval import build, candidates, release_source, write
from clinical_sim.view_expansion import document_targets, medication_key, select_admissions


class ExpandedEvaluationTests(unittest.TestCase):
    def test_exclude_every_sibling_and_select_without_answers(self):
        def row(chart, group, events, triage=True):
            return dict(chart=chart, group=group, events=events, triage=triage, size=100)
        rows = [row('pilot', 'a', 1), row('sibling', 'a', 70), row('short', 'b', 2),
                row('long', 'b', 30), row('missing', 'c', 0, False), row('present', 'c', 0)]
        for order in (rows, rows[::-1]):
            self.assertEqual([r['chart'] for r in select_admissions(order, 'pilot')], ['long', 'present'])

    def test_delay_uses_both_clocks_and_only_explicit_targets(self):
        def event(text, minute):
            return dict(source_row=dict(event_txt=text, administration_hour=5/60,
                                        documentation_hour=(5+minute)/60))
        fields = {'a': event('Not Given', 59), 'b': event('Not Given', 60),
                  'c': event('Hold Dose', 90), 'd': event('Partial Administered', 75)}
        key = medication_key(fields, ['a', 'b'])
        self.assertEqual(key['delay_minutes'], {'a': 59, 'b': 60})
        self.assertEqual(key['delayed_at_least_one_hour'], ['b'])
        self.assertEqual(key['other_event_types'], ['c', 'd'])
        with self.assertRaises(ValueError):
            medication_key({'a': event('Not Given', -1)}, ['a'])

    def test_note_selection_uses_dates_and_validates_duplicate_groups(self):
        fields = {}
        for day in (3, 1, 2):
            stamp = f'2020-01-0{day}T01:02:03+00:00'
            for prefix in ('note', 'report'):
                fields[prefix + str(day)] = dict(clocks={'effectiveDateTime': stamp},
                                                 inline_text=[{'sha256': str(day)}])
        target = document_targets(fields)
        self.assertEqual(target['earliest'], ['note1', 'report1'])
        self.assertEqual(target['latest'], ['note3', 'report3'])
        self.assertNotIn('note2', target['compare'])
        fields['note2']['inline_text'][0]['sha256'] = 'different'
        with self.assertRaises(ValueError):
            document_targets(fields)

    def test_scope_drift_blocks_execution_before_inference(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'release'
            build('synthetic', folder)
            manifest, _ = candidates(folder)
            release_source(folder, manifest, 'example-a')
            manifest['snapshots']['example-a']['scope'] = {'temporal_policy': 'changed'}
            with self.assertRaisesRegex(ValueError, 'scope'):
                release_source(folder, manifest, 'example-a')
            manifest['suite'] = 'expanded'
            write(folder / 'manifest.json', manifest)
            with self.assertRaises(ValueError):
                candidates(folder)
