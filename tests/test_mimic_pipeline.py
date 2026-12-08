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

    def test_missing_receipt_stops_import_before_network(self):
        from clinical_sim import mimic_smoke

        pipeline.build(self.args)
        for chart in self.out.glob('case-*'):
            (chart / 'validation').mkdir()
            (chart / 'validation/outcome.json').write_text(
                '{"resourceType":"OperationOutcome","issue":[{"severity":"information"}]}')
        with patch.object(mimic_smoke, 'Client', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, 'bound R4 validation'):
                mimic_smoke.run(self.out, self.root / 'check', 'http://localhost/fhir', True)

    def test_ambiguous_dictionary_cannot_multiply_events(self):
        self.table('d_labitems', 'itemid label fluid', [7, 'A', 'Blood'], [7, 'B', 'Blood'])
        with self.assertRaisesRegex(ValueError, 'Duplicate itemid'):
            pipeline.build(self.args)
        self.assertFalse(self.out.exists())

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
            quality = root / chart / 'private/quality.json'
            pins = {c['chart']: c['quality_sha256'] for c in meta['cases']}
            self.assertEqual(pipeline.raw.checksum(quality), pins[chart])
            streams = view_eval.read(quality)['streams']
            self.assertEqual(streams['icu_vitals'], {'status': 'module_not_loaded'})
            self.assertEqual(streams['labs']['considered'], sum(streams['labs']['buckets'].values()))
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

    def test_calendar_coordinates_and_imprecise_clocks(self):
        start = '2100-01-01 00:00:00'
        self.table('emar', 'subject_id hadm_id charttime storetime medication event_txt',
                   [1, 11, start, '2100-01-01 01:00:00.123456', 'Visible', 'Not Given'],
                   [1, 11, '2100-01-01', start, 'DATE_ONLY_EVENT', 'Given'],
                   [1, 11, start, '2100-01-01', 'DATE_ONLY_STORE', 'Given'])
        pipeline.build(self.args)
        meta = view_eval.read(self.out / 'manifest.private.json')
        self.assertEqual(meta['temporal_counts']['medication_events'],
                         {'medication_events': 1, 'uncertain': 2})
        entry = next(c for c in meta['cases'] if c['hadm_id'] == '11')
        folder = self.out / entry['chart']
        check_projection(folder)
        bundle = view_eval.read(folder / 'bundle.json')
        self.assertNotIn('DATE_ONLY', str(bundle))
        resources = {e['resource']['resourceType']: e['resource'] for e in bundle['entry']}
        instant = '2100-01-01T00:00:00+00:00'
        self.assertEqual(resources['Encounter']['period'], {'start': instant})
        self.assertEqual(resources['Observation']['effectiveDateTime'], instant)
        self.assertNotIn('issued', resources['Observation'])
        med = resources['MedicationAdministration']
        self.assertEqual(med['effectiveDateTime'], instant)
        self.assertNotIn('effectivePeriod', med)
        self.assertEqual(med['status'], 'unknown')
        ext = {x['url'].split('/')[-1]: x for x in med['extension']}
        self.assertEqual(ext['stored-clock']['valueDateTime'], '2100-01-01T01:00:00.123456+00:00')
        self.assertEqual(ext['clock-basis']['valueCode'], 'deidentified-wall-clock')

    def test_unknown_admission_and_death_precision_do_not_select(self):
        start = '2100-01-01 00:00:00'
        cutoff = '2100-01-02 00:00:00'
        self.table('admissions', 'subject_id hadm_id admission_type admittime dischtime deathtime',
                   [1, 11, 'URGENT', '2100-01-01', cutoff, None],
                   [1, 12, 'URGENT', start, cutoff, '2100-01-02'])
        self.args.screen_only = True
        summary = pipeline.build(self.args)
        self.assertEqual(summary['screen'], {'invalid_interval': 1, 'uncertain_death_time': 1})
        self.assertEqual(summary['admissions'], 0)

    def test_ed_proxy_is_not_a_measured_time(self):
        self.args.ed = self.root
        arrival = '2099-12-31 22:00:00'
        self.table('edstays', 'subject_id hadm_id stay_id intime outtime',
                   [1, 11, 3, arrival, '2100-01-01 00:05:00'],
                   [1, 11, 4, '2100-01-01', '2100-01-01 00:10:00'])
        self.table('triage', 'subject_id stay_id chiefcomplaint acuity pain temperature '
                   'heartrate resprate o2sat sbp dbp', [1, 3, 'Example', 2, 0, 38, 100, 20, 97, 120, 80])
        self.table('vitalsign', 'subject_id stay_id charttime temperature heartrate resprate o2sat sbp dbp',
                   [1, 3, arrival, 37, 95, 20, 98, 118, 78])
        self.table('medrecon', 'subject_id stay_id charttime name',
                   [1, 3, '2100-01-01', 'DATE_ONLY_HISTORY'], [1, 3, arrival, 'Example'])
        pipeline.build(self.args)
        meta = view_eval.read(self.out / 'manifest.private.json')
        self.assertEqual(meta['temporal_counts']['home_medications_charttime_only']['uncertain'], 1)
        entry = next(c for c in meta['cases'] if c['hadm_id'] == '11')
        folder = self.out / entry['chart']
        check_projection(folder)
        bundle = view_eval.read(folder / 'bundle.json')
        self.assertNotIn('DATE_ONLY_HISTORY', str(bundle))
        obs = {e['resource']['code']['text']:e['resource'] for e in bundle['entry']
               if e['resource']['resourceType']=='Observation'}
        self.assertNotIn('effectiveDateTime', obs['ED triage data'])
        self.assertEqual(obs['ED vital signs']['effectiveDateTime'], '2099-12-31T22:00:00+00:00')
        self.assertFalse(any(c['code']['text']=='event_clock' for c in obs['ED vital signs']['component']))
