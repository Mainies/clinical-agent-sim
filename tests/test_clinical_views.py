"""Shared chart indexes must survive independent reads without changing clinical meaning."""
import copy
import json
import unittest

from clinical_sim.clinical_views import VIEW_NAMES, build_views
from clinical_sim.convert import make_bundle
from clinical_sim.mimic import CODE, EXT, extensions


def fields(row):
    return [(field['label'], field['value']) for field in row['fields']]


class ClinicalViewsTests(unittest.TestCase):
    def test_reported_complaint_requires_loinc_namespace(self):
        record = {'resourceType': 'Observation', 'id': 'ed', 'valueString': 'Original wording',
                  'code': {'coding': [{'system': 'http://loinc.org', 'code': '8661-1'}]}}
        row, = build_views([record])['presentation']
        self.assertEqual(row['title'], 'Reported chief complaint')
        self.assertEqual(fields(row), [('Recorded value', 'Original wording')])
        record['code']['coding'][0]['system'] = 'urn:other'
        self.assertFalse(build_views([record])['presentation'])

    def test_standard_complaint_is_distinct_from_encounter_reason(self):
        complaint = {'resourceType': 'Observation', 'id': 'c', 'valueString': 'Reported symptom',
                     'code': {'coding': [{'system': 'http://loinc.org', 'code': '10154-3'}]}}
        visit = {'resourceType': 'Encounter', 'id': 'v', 'reasonCode': [{'text': 'Different reason'}]}
        rows = build_views([complaint, visit])['presentation']
        self.assertEqual([(r['title'], fields(r)) for r in rows], [
            ('Encounter reason', [('Reason', 'Different reason')]),
            ('Chief complaint', [('Recorded value', 'Reported symptom')]),
        ])

    def test_presentation_uses_only_identified_source_fields(self):
        case = dict(demographics={}, chief_complaint='Original complaint', history=[{'content': 'History'}],
                    exam=[], labs=[], imaging=['Image description'], other_data=[])
        bundle, *_ = make_bundle(case)
        records = [entry['resource'] for entry in bundle['entry']]
        triage = {
            'resourceType': 'Observation', 'id': 'triage', 'status': 'unknown',
            'code': {'coding': [{'system': CODE + 'mimic-ed-table', 'code': 'triage'}]},
            'component': [
                {'code': {'text': 'Pain'}, 'valueQuantity': {'value': 0}},
                {'code': {'text': 'Complaint'}, 'valueString': 'Original words'},
                {'code': {'text': 'Temperature'}, 'dataAbsentReason': {'text': 'Unknown'}},
            ],
            'extension': extensions('/triage/0', {'arrival_hour': -1}, 'Arrival proxy'),
        }
        foreign = dict(triage, id='other', code={'coding': [{'system': 'urn:other', 'code': 'triage'}]})
        views = build_views([*records, triage, foreign])
        self.assertEqual(views['documentation'], [])
        self.assertEqual(len(views['presentation']), 2)
        rows = {r['title']: fields(r) for r in views['presentation']}
        self.assertIn(('Recorded value', 'Original complaint'), rows['Chief complaint'])
        self.assertEqual(rows['ED triage'], [
            ('Pain', '0'), ('Complaint', 'Original words'), ('Temperature (absent)', 'Unknown'),
            ('Observation offset', '-1 h from admission'), ('Timing basis', 'Arrival proxy'),
        ])

    def test_administration_preserves_action_and_clocks_even_when_status_unknown(self):
        source = {'event_txt': 'Not Given', 'administration_hour': 0, 'documentation_hour': 1.75,
                  'other': 'not an event'}
        record = {
            'resourceType': 'MedicationAdministration', 'id': 'm', 'status': 'unknown',
            'medicationCodeableConcept': {'text': 'Example'},
            'extension': extensions('/events/0', source, 'Recorded within cutoff'),
            'effectivePeriod': {'extension': [{'url': EXT + 'observed-hour', 'valueDecimal': 0}]},
            'note': [{'text': 'Not Given'}, {'text': 'Separate note'}],
            'meta': {'versionId': '5', 'lastUpdated': '2099-01-01'},
        }
        order = dict(record, resourceType='MedicationRequest')
        row, = build_views([order, record])['medication_administration']
        self.assertEqual((row['ref'], row['version'], row['status'], row['title']),
                         ('MedicationAdministration/m', '5', 'unknown', 'Example'))
        self.assertEqual(fields(row), [
            ('Event', 'Not Given'), ('Note', 'Separate note'), ('Event offset', '0 h from admission'),
            ('Documentation offset', '1.75 h from admission'), ('Timing basis', 'Recorded within cutoff'),
        ])

    def test_document_directory_and_encounter_reason_do_not_fetch_or_invent_content(self):
        document = {'resourceType': 'DocumentReference', 'id': 'd', 'status': 'current',
                    'content': [{'attachment': {'title': 'Recorded note', 'contentType': 'text/plain',
                                                'url': 'https://invalid.example/do-not-fetch'}}]}
        report = {'resourceType': 'DiagnosticReport', 'id': 'r', 'code': {'text': 'Report'},
                  'effectiveDateTime': '2020-01-02', 'issued': '2020-01-03T04:00:00Z'}
        encounter = {'resourceType': 'Encounter', 'id': 'e', 'reasonCode': [{'text': 'Visit reason'}]}
        views = build_views([
            document, report, encounter, dict(encounter, id='empty', reasonCode=[]),
            dict(document, id='meta', description='Chart scope and provenance'),
            dict(document, id='demo', description='Demographics'),
        ])
        self.assertEqual([r['title'] for r in views['documentation']], ['Report', 'Recorded note'])
        self.assertEqual(fields(views['documentation'][0]),
                         [('Effective', '2020-01-02'), ('Issued', '2020-01-03T04:00:00Z')])
        self.assertNotIn('do-not-fetch', json.dumps(views))
        self.assertEqual(fields(views['presentation'][0]), [('Reason', 'Visit reason')])

    def test_paging_is_record_local_stable_and_preserves_dose_qualifiers(self):
        event = {'resourceType': 'MedicationAdministration', 'id': 'z', 'status': 'not-done',
                 'medicationReference': {'reference': 'Medication/x'},
                 'statusReason': [{'text': 'Declined'}], 'effectivePeriod': {'end': '2020-01-02'},
                 'dosage': {'dose': {'value': 2, 'comparator': '<', 'unit': 'mg'}}}
        other = dict(event, id='a')
        records = [event, other]
        original = copy.deepcopy(records)
        views = build_views(records)
        self.assertEqual(tuple(views), VIEW_NAMES)
        self.assertEqual(records, original)
        self.assertEqual(views, build_views(records[::-1]))
        rows = views['medication_administration']
        self.assertEqual([r['ref'] for r in rows], ['MedicationAdministration/a', 'MedicationAdministration/z'])
        self.assertEqual(rows[1], build_views([event])['medication_administration'][0])
        self.assertEqual(fields(rows[1]), [('Status reason', 'Declined'), ('Recorded dose', '<2 mg'),
                                          ('Effective end', '2020-01-02')])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            build_views([event, event])
