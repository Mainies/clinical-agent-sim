"""Synthetic calendar and gateway checks. No patient files or server required."""
import copy
import unittest
from urllib.parse import parse_qs, urlsplit

from clinical_sim import clinical_time, mimic, mimic_extract
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.mimic_smoke import check_calendar_search


def packet():
    strict = {name: [] for name in mimic_extract.STRICT}
    strict.update(
        case={'admission_clock': '2100-01-01 12:00:00'},
        cutoff_hours_after_hospital_admission=24,
        labs=[dict(label=label, observed_hour=0, available_hour=1,
                   event_clock='2100-01-01 12:00:00', stored_clock='2100-01-01 13:00:00')
              for label in ('alpha', 'beta', 'beta')],
    )
    return dict(strict_24h_evidence=strict,
                supplementary_context={name: [] for name in mimic_extract.CONTEXT})


class CalendarTests(unittest.TestCase):
    def test_coordinate_requires_explicit_naive_time(self):
        self.assertEqual(clinical_time.coordinate('2100-01-02 00:00:00.100'),
                         '2100-01-02T00:00:00.100+00:00')
        for invalid in ('2100-01-02', '2100-01-02 12:00', '2100-01-02T00:00:00Z',
                        '2100-01-02T00:00:00-05:00', '2100-02-30 00:00:00',
                        '2100-01-02T00:00:00.1234567'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                clinical_time.coordinate(invalid)

    def test_calendar_and_offset_must_agree(self):
        source = packet()
        source['strict_24h_evidence']['labs'][0]['stored_clock'] = '2100-01-03 12:00:00'
        with self.assertRaisesRegex(ValueError, 'disagree'):
            mimic.convert(source, 'fixture')

    def test_calendar_events_require_a_matching_admission_clock(self):
        source = packet()
        del source['strict_24h_evidence']['case']['admission_clock']
        with self.assertRaisesRegex(ValueError, 'admission clock'):
            mimic.convert(source, 'fixture')

    def test_ids_survive_reordering_and_retain_duplicates(self):
        def identities(source):
            bundle = mimic.convert(source, 'fixture')[0]
            return sorted((r['code']['text'], r['id']) for e in bundle['entry']
                          if (r := e['resource'])['resourceType'] == 'Observation')

        source = packet()
        before = identities(source)
        self.assertEqual(len(set(before)), 3)
        source['strict_24h_evidence']['labs'].reverse()
        self.assertEqual(identities(source), before)

    def test_native_search_counts_pages_and_detects_ignored_filter(self):
        bundle = mimic.convert(packet(), 'fixture')[0]
        resources = [e['resource'] for e in bundle['entry'] if e['resource']['resourceType']=='Observation']
        ignore_filter = False

        def transport(url, timeout):
            query = parse_qs(urlsplit(url).query)
            self.assertIn('patient', query)
            self.assertTrue(query['date'][0].endswith('+00:00'))
            after = query['date'][0].startswith('ge2100-01-03')
            body = dict(resourceType='Bundle', type='searchset')
            if ignore_filter or not after:
                if 'page' in query:
                    body['entry'] = [dict(resource=copy.deepcopy(r)) for r in resources[1:]]
                else:
                    body['entry'] = [dict(resource=copy.deepcopy(resources[0]))]
                    body['link'] = [dict(relation='next',url=url+'&page=2')]
            return 200, body

        access = FhirAccess(bundle, transport=transport)
        self.assertEqual(check_calendar_search(access), 2)
        ignore_filter = True
        with self.assertRaisesRegex(ValueError, 'search differs'):
            check_calendar_search(access)
