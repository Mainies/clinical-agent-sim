"""Exercise the public rendering and projection paths with synthetic FHIR records."""
import copy
import json
import unittest

from clinical_sim import clinical_time
from clinical_sim.mimic import EXT, calendar_fields, extensions
from clinical_sim.rendering import ObservationRenderer


def page(*records):
    return {'fhir': {'resourceType': 'Bundle', 'type': 'searchset', 'total': 8,
                     'link': [{'relation': 'next', 'url': 'next-page'}],
                     'entry': [{'resource': r} for r in records]}}


class ClinicalListTests(unittest.TestCase):
    def setUp(self):
        self.view = ObservationRenderer('clinical_list')
        self.compact = ObservationRenderer('compact')
        self.med = {
            'resourceType': 'MedicationAdministration', 'id': 'm', 'meta': {'versionId': '7'},
            'status': 'unknown', 'medicationCodeableConcept': {'text': 'Example'},
            'note': [{'text': 'Not Given'}],
            'effectivePeriod': {'extension': [{'url': EXT + 'observed-hour', 'valueDecimal': 0}]},
            'extension': extensions('/events/0', {'event_txt': 'Not Given', 'administration_hour': 0,
                                                   'documentation_hour': 3}, 'Documented by cutoff'),
        }

    def test_negation_version_paging_and_drill_down(self):
        result = page(self.med)
        original = copy.deepcopy(result)
        index = [{'reference': 'MedicationAdministration/m', 'version': '7', 'sha256': 'fixture'}]
        text, represented = self.view.project('fhir_next_page', result, index)
        self.assertEqual(index, represented)
        self.assertEqual(result, original)
        for marker in ('[MedicationAdministration/m]', '"versionId":"7"', 'status "unknown"',
                       'Not Given', '"observed-hour":0', '"available-hour":3', 'Documented by cutoff',
                       'next-page', '"total":8', 'fhir_read'):
            self.assertIn(marker, text)
        self.assertLess(len(text.encode()), len(self.compact.render('fhir_next_page', result).encode()))
        self.assertEqual(json.loads(self.view.render('fhir_read', {'fhir': self.med})), {'fhir': self.med})

    def test_observation_qualifiers_and_missing_documentation(self):
        lab = {'resourceType': 'Observation', 'id': 'o', 'status': 'preliminary',
               'code': {'text': 'Example'}, 'valueQuantity': {'value': 5, 'comparator': '<', 'unit': 'µg/L'},
               'referenceRange': [{'text': 'Upper bound unknown'}],
               'extension': extensions('/rows/0', {'chart_hour': -1, 'comments': None},
                                       'Chart time only, documentation unavailable')}
        text = self.view.render('fhir_search', page(lab))
        for marker in ('[Observation/o]', 'preliminary', '"comparator":"<"', 'µg/L',
                       'Upper bound unknown', '"observed-hour":-1', '"comments":null',
                       'documentation unavailable'):
            self.assertIn(marker, text)
        self.assertNotIn('available-hour', text)

    def test_source_qualifiers_are_explicit_and_original_replay_remains_available(self):
        lab = dict(resourceType='Observation', id='q', valueString='<5',
                   extension=extensions('/lab', {'chart_hour': 0, 'unit': 'mg/L'}, 'Recorded'))
        order = dict(resourceType='MedicationRequest', id='hold', doNotPerform=True)
        result = page(lab, order)
        for renderer in (self.compact, self.view):
            text = renderer.render('fhir_search', result)
            self.assertIn('Source unit "mg/L"', text)
            self.assertIn('Do not perform this order', text)
            old = ObservationRenderer(renderer.mode, version='1').render('fhir_search', result)
            self.assertNotIn('Source unit ', old)
            self.assertNotIn('Do not perform this order', old)
            self.assertIn('doNotPerform true', old)

    def test_calendar_packet_uses_compact_list_and_keeps_legacy_fallback(self):
        row = dict(event_clock='2100-01-01 10:00:00.000001', stored_clock='2100-01-01 11:00:00.000001',
                   observed_hour=0, available_hour=1, unit='mg/L')
        lab = dict(resourceType='Observation', id='q', valueString='<5',
                   extension=extensions('/lab', row, 'Recorded'))
        calendar_fields(lab, row, clinical_time.parse(row['event_clock']))
        result = page(lab)
        text = self.view.render('fhir_search', result)
        for marker in ('Clinical list.', 'Source unit "mg/L"', 'Offset is synthetic.',
                       'effectiveDateTime "2100-01-01T10:00:00.000001+00:00"',
                       'Stored (documentation proxy) "2100-01-01T11:00:00.000001+00:00"'):
            self.assertIn(marker, text)
        legacy = ObservationRenderer('clinical_list', version='1').render('fhir_search', result)
        self.assertNotIn('Clinical list.', legacy)
        self.assertIn(EXT + 'stored-clock', legacy)

    def test_unknown_and_ambiguous_extensions_fall_back_without_loss(self):
        for extra in ({'url': 'https://other.invalid/observed-hour', 'valueDecimal': 9},
                      {'url': EXT + 'observed-hour', 'valueDecimal': 9}):
            record = copy.deepcopy(self.med)
            record['extension'].append(extra)
            result = page(record, {'resourceType': 'OperationOutcome', 'issue': [{'diagnostics': 'warning'}]})
            self.assertEqual(self.view.render('fhir_search', result), self.compact.render('fhir_search', result))
