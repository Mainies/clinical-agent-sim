"""Synthetic checks for private accounting and one-to-one publication."""
import unittest

from clinical_sim import mimic, mimic_extract, mimic_quality


class QualityTests(unittest.TestCase):
    def setUp(self):
        strict = dict(case={}, cutoff_hours_after_hospital_admission=24,
                      **{k: [] for k in mimic_extract.STRICT})
        row = dict(medication='Example', event_txt=None, administration_hour=1, documentation_hour=2)
        strict['medication_events'] = [row, row.copy()]
        self.packet = dict(strict_24h_evidence=strict,
                           supplementary_context={k: [] for k in mimic_extract.CONTEXT})
        self.bundle, self.ledger, *_ = mimic.convert(self.packet, 'case-1')
        self.counts = dict(medication_events=dict(medication_events=2), labs=dict(late_record=1))

    def report(self):
        return mimic_quality.report(self.packet, self.bundle, self.ledger, ['hosp'], self.counts)['streams']

    def test_absence_and_duplicate_values(self):
        streams = self.report()
        self.assertEqual(streams['labs']['status'], 'excluded')
        self.assertEqual(streams['microbiology_results']['status'], 'no_linked_rows')
        self.assertEqual(streams['triage'], dict(status='module_not_loaded'))
        meds = streams['medication_events']
        self.assertEqual(meds['published'], 2)
        self.assertEqual(meds['missing_among_published']['event_txt'], 2)

    def test_dropped_row(self):
        self.counts['medication_events']['medication_events'] += 1
        with self.assertRaisesRegex(ValueError, 'count mismatch'):
            self.report()

    def test_wrong_pointer(self):
        self.ledger[-1]['pointer'] = self.ledger[-2]['pointer']
        with self.assertRaisesRegex(ValueError, 'ledger'):
            self.report()

    def test_changed_payload(self):
        self.packet['strict_24h_evidence']['medication_events'][0]['medication'] = 'Changed'
        with self.assertRaisesRegex(ValueError, 'source projection'):
            self.report()
