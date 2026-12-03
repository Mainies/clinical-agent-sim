"""Synthetic clocks only. The raw demo and DuckDB are optional audit inputs."""
from collections import Counter, defaultdict
import unittest

from clinical_sim.mimic import convert
from clinical_sim.temporal_audit import STRICT, WEAK, ED_LABS, bucket, inspect_bundle, landmark, seconds


class TemporalAuditTests(unittest.TestCase):
    def test_inclusive_boundaries_and_distinct_exclusions(self):
        for t, a, reason in [(0,0,'included'), (86400,86400,'included'), (0,86401,'late'),
                             (86401,86401,'after'), (-1,0,'pre'), (None,0,'missing_event'),
                             (1,None,'missing_store'), (1,0,'reversed')]:
            self.assertEqual(bucket(t,a), reason)
        self.assertEqual(bucket(1,2,False), 'non_numeric')
        self.assertEqual(seconds(-7/3600), -7)
        with self.assertRaises(ValueError):
            seconds(.5/3600)

    def test_landmark_counts_delayed_and_tied_rows(self):
        data = [('a',-1,0), ('a',0,0), ('a',0,3600), ('b',1,3600)]
        self.assertEqual(landmark(data,0)['visible'], dict(rows=2,admissions=1))
        self.assertEqual(landmark(data,0)['premature'], dict(rows=1,admissions=1))
        self.assertEqual(landmark(data,1)['visible'], dict(rows=4,admissions=2))

    def fixture(self):
        strict = {k:[] for k in STRICT}
        strict.update(case={}, cutoff_hours_after_hospital_admission=24,
                      labs=[dict(source_event_id='test', observed_hour=0, available_hour=1)])
        supp = {k:[] for k in (*WEAK, ED_LABS)}
        supp['triage'] = [dict(arrival_hour=-1, acuity=1)]
        visible = dict(strict_24h_evidence=strict, supplementary_context=supp)
        return visible, convert(visible,'synthetic')[0]

    def test_proxy_cannot_gain_availability(self):
        visible,bundle = self.fixture()
        counts = Counter()
        inspect_bundle('test',visible,bundle,defaultdict(Counter),counts)
        self.assertEqual((counts['observed-hour'],counts['available-hour']), (2,1))
        ext = bundle['entry'][-1]['resource']['extension']
        ext.append(dict(url=ext[-1]['url'].rsplit('/',1)[0]+'/available-hour',valueDecimal=0))
        with self.assertRaisesRegex(ValueError,'FHIR time'):
            inspect_bundle('test',visible,bundle,defaultdict(Counter),Counter())

    def test_detects_drift_even_when_source_row_still_matches(self):
        visible,bundle = self.fixture()
        for entry in bundle['entry']:
            for ext in entry['resource']['extension']:
                if ext['url'].endswith('/available-hour'):
                    ext['valueDecimal'] += 1/3600
        with self.assertRaisesRegex(ValueError,'FHIR time'):
            inspect_bundle('test',visible,bundle,defaultdict(Counter),Counter())
