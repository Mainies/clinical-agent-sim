"""Synthetic raw tables exercise the same selection and chart path as a local release."""
import argparse
import csv
import gzip
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clinical_sim import mimic_pipeline as pipeline, view_eval
from clinical_sim.app import Workspace
from clinical_sim.mimic_smoke import check_projection


@unittest.skipUnless(importlib.util.find_spec('duckdb'), 'install requirements-mimic.txt')
class PipelineTests(unittest.TestCase):
    def table(self, name, columns, *rows):
        with gzip.open(self.root / (name + '.csv.gz'), 'wt', newline='') as f:
            writer = csv.writer(f)
            headers = columns.split()
            writer.writerow(headers)
            for row in rows:
                self.assertEqual(len(row), len(headers))
                writer.writerow(row)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'release'
        self.args = argparse.Namespace(hosp=self.root, icu=None, ed=None, release='fixture',
                                       out=self.out, subjects=None, exclude_subjects=None, limit_patients=None, screen_only=False,
                                       screen='infection', rules=pipeline.raw.RULES)
        start, cutoff = '2100-01-01 00:00:00', '2100-01-02 00:00:00'
        self.table('patients', 'subject_id gender anchor_age anchor_year',
                   [1, 'F', 51, 2100], [2, 'M', 63, 2100])
        self.table('admissions', 'subject_id hadm_id admission_type admittime dischtime deathtime',
                   *[[1, i, 'URGENT', start, cutoff, None] for i in (11, 12)],
                   [2, 21, 'URGENT', start, cutoff, None],
                   [2, 22, 'URGENT', start, cutoff, cutoff],
                   [2, 23, 'URGENT', start, '2100-01-01 23:59:59', None])
        self.table('d_icd_diagnoses', 'icd_version icd_code long_title',
                   [10, 'A419', 'PRIVATE_DIAGNOSIS'], [10, 'ZZZ', 'Other'])
        self.table('diagnoses_icd', 'subject_id hadm_id seq_num icd_version icd_code',
                   [1, 11, 1, 10, 'A41.9'], [1, 12, 1, 10, 'A419'],
                   [2, 21, 1, 10, 'ZZZ'], [2, 21, 2, 10, 'A419'],
                   [2, 22, 1, 10, 'A419'], [2, 23, 1, 10, 'A419'])
        self.table('d_labitems', 'itemid label fluid', [7, 'Example', 'Blood'])
        self.table('labevents', 'subject_id hadm_id charttime storetime labevent_id itemid '
                   'value valuenum valueuom ref_range_lower ref_range_upper flag comments',
                   *[[person, 11, event, available, i, 7, value, 5, 'mg/L', None, None, None, None]
                     for i, (person, event, available, value) in enumerate([
                         (1, start, cutoff, '<5'), (1, start, cutoff + '.000001', 'LATE'),
                         (1, cutoff, start, 'REVERSED'), (1, start, None, 'UNKNOWN'),
                         (2, start, cutoff, 'FOREIGN')])])
        self.table('emar', 'subject_id hadm_id charttime storetime medication event_txt',
                   [1, 11, start, cutoff, 'Example', 'Not Given'])
        self.table('microbiologyevents', 'subject_id hadm_id charttime storetime microevent_id '
                   'micro_specimen_id spec_type_desc test_name org_name ab_name interpretation quantity comments',
                   [1, 11, start, None, 1, 2, 'Example', 'Example', 'HIDDEN', '', '', '', ''])

    def test_build_and_relocate(self):
        self.args.limit_patients = 1
        report = pipeline.build(self.args)
        self.assertEqual(report['screen'], dict(eligible=2, outside_screen=1, died_by_cutoff=1,
                                                left_before_cutoff=1))
        self.assertEqual((report['patients'], report['admissions'], report['questions']), (1, 2, 2))
        self.assertEqual(report['visible_rows']['labs'], 1)
        with self.assertRaises(ValueError):
            pipeline.build(self.args)
        root = self.out.rename(self.root / 'moved')
        meta = view_eval.read(root / 'manifest.private.json')
        self.assertEqual(len({c['patient_group'] for c in meta['cases']}), 1)
        self.assertEqual(meta['temporal_counts']['labs'], dict(labs=1, uncertain=2, late_record=1))
        folder = root / 'evaluation'
        manifest, items = view_eval.candidates(folder)
        self.assertEqual(len(items), 2)
        for item in items.values():
            chart = item['chart']
            check_projection(root / chart)
            view_eval.release_source(folder, manifest, chart)
        public = ''.join(p.read_text() for p in root.glob('case-*/bundle.json'))
        self.assertIn('<5', public)
        for forbidden in ('PRIVATE_DIAGNOSIS', 'A419', 'LATE', 'REVERSED', 'UNKNOWN', 'FOREIGN', 'HIDDEN'):
            self.assertNotIn(forbidden, public)
        refs = view_eval.read(folder / 'private/references.json')
        self.assertEqual(sorted(len(r['anchors']) for r in refs.values()), [0, 1])
        with patch('clinical_sim.app.ModelConfig.from_env', side_effect=AssertionError):
            workspace = Workspace(cohort=root / 'cohort.json')
        self.assertTrue(workspace.status()['chart_only'])
        self.assertFalse(workspace.status()['model']['configured'])
        with self.assertRaisesRegex(ValueError, 'chart review only'):
            workspace.start('agent', 'Read chart', workspace.selected_case)

    def test_screen_without_event_tables_and_failed_build(self):
        (self.root / 'emar.csv.gz').unlink()
        self.args.screen_only = True
        self.args.screen = 'all'
        self.assertEqual(pipeline.build(self.args)['admissions'], 3)
        self.assertFalse(self.out.exists())
        self.args.screen_only = False
        with self.assertRaisesRegex(ValueError, 'emar'):
            pipeline.build(self.args)
        self.assertFalse(self.out.exists())


    def test_patient_filters_precede_sampling(self):
        self.args.screen_only = True
        self.args.screen = 'all'
        self.args.limit_patients = 1
        self.args.subjects = self.root / 'selection'
        self.args.subjects.write_text('1\n')
        self.assertEqual(pipeline.build(self.args)['admissions'], 2)
        self.args.exclude_subjects = self.args.subjects
        with self.assertRaisesRegex(ValueError, 'overlap'):
            pipeline.build(self.args)
        self.args.subjects = None
        self.assertEqual(pipeline.build(self.args)['admissions'], 1)
