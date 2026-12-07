"""Exercise the public rendering and projection paths with synthetic FHIR records."""
import copy
import json
import unittest

from clinical_sim.mimic import EXT, extensions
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

    def test_unknown_and_ambiguous_extensions_fall_back_without_loss(self):
        for extra in ({'url': 'https://other.invalid/observed-hour', 'valueDecimal': 9},
                      {'url': EXT + 'observed-hour', 'valueDecimal': 9}):
            record = copy.deepcopy(self.med)
            record['extension'].append(extra)
            result = page(record, {'resourceType': 'OperationOutcome', 'issue': [{'diagnostics': 'warning'}]})
            self.assertEqual(self.view.render('fhir_search', result), self.compact.render('fhir_search', result))
