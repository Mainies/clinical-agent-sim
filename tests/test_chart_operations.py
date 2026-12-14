"""Clinical regressions for the shared chart projections, using fictional records."""
import unittest

from clinical_sim.chart_operations import build_operations, dependencies
from clinical_sim.clinical_views import record_context
from clinical_sim.mimic import EXT, extensions
from clinical_sim.navigation import OBSERVATION_CATEGORY
from clinical_sim.reference_patient import compile_chart


def fields(row):
    return {field['label']: field['value'] for field in row['fields']}


def lab(identity, hour, unit='mmol/L'):
    return dict(resourceType='Observation', id=identity, status='final',
                category=[dict(coding=[dict(system=OBSERVATION_CATEGORY, code='laboratory')])],
                code=dict(text='Example assay', coding=[dict(system='urn:example', code='test')]),
                encounter=dict(reference='Encounter/one'), valueQuantity=dict(value=0, unit=unit, comparator='<'),
                extension=extensions('/example', dict(observed_hour=hour, available_hour=hour+2), 'Recorded'))


class ChartOperations(unittest.TestCase):
    def test_browser_context_and_review_keep_source_units_clock_and_prohibition(self):
        result = lab('qualified', 0)
        del result['valueQuantity']
        result.update(valueString='<5', meta={'versionId': '2'}, extension=[
            {'url': EXT+'source-row', 'valueString': '{"unit":"mg/L","unrelated":"omit"}'},
            {'url': EXT+'source-row', 'valueString': 'invalid'},
            {'url': EXT+'source-unit', 'valueString': 'mg/L'},
            {'url': EXT+'clock-basis', 'valueCode': 'deidentified-wall-clock'},
            {'url': EXT+'stored-clock', 'valueDateTime': '2026-01-02T08:00:00+00:00'},
        ])
        order = dict(resourceType='MedicationRequest', id='stop', doNotPerform=True, status='active')
        records = [result, order]
        context = record_context(records)
        self.assertEqual(context['Observation/qualified'], {
            'version': '2', 'units': ['mg/L'], 'clock_basis': 'deidentified-wall-clock',
            'stored_clock': '2026-01-02T08:00:00+00:00',
        })
        self.assertEqual(context['MedicationRequest/stop'], {'do_not_perform': True})
        operations = build_operations(records)
        row = fields(operations['lab_trends'][0])
        self.assertEqual((row['Result'], row['Source unit']), ('<5', 'mg/L'))
        self.assertEqual(row['Stored (documentation proxy)'], context['Observation/qualified']['stored_clock'])
        self.assertEqual(fields(operations['medication_review'][0])['Do not perform'], 'True')

    def test_robin_morning_review_and_linked_orders(self):
        bundle, _, refs = compile_chart()
        records = {e['request']['url']: e['resource'] for e in bundle['entry']}
        views = build_operations(records)
        self.assertEqual(views, build_operations(reversed(list(records.values()))))
        self.assertEqual(views['recent_documents'][0]['ref'], refs['n9'])
        meds = {row['ref']: fields(row) for row in views['medication_review']}
        self.assertEqual(meds[refs['o7']]['Route'], 'oral')
        self.assertEqual(meds[refs['o7']]['Linked events'], 'No linked administration in this snapshot')
        self.assertEqual(meds[refs['o2']]['Route'], 'IV')
        by_order = {row['ref']: row for row in views['medication_review']}
        self.assertEqual(by_order[refs['o2']]['preview']['status'], 'completed')
        self.assertEqual(by_order[refs['o5']]['linked_count'], 2)
        self.assertEqual(by_order[refs['o5']]['preview']['status'], 'not-done')
        renal = [fields(r)['Result'] for r in views['lab_trends'] if r['title'] == 'Creatinine']
        self.assertEqual(renal[:4], ['138 umol/L', '161 umol/L', '184 umol/L', '112 umol/L'])
        # Event counts come from the pinned directory. Reconstruct the clinical
        # fields from the declared reads and check counts in the paging tests.
        for name, rows in views.items():
            for row in rows:
                subset = [records[k] for k in [row['ref'], *dependencies(name, row, records)]]
                rebuilt = next(r for r in build_operations(subset)[name] if r['ref'] == row['ref'])
                if row.get('linked_count', 0) > 1:
                    self.assertEqual(rebuilt['linked_count'], 1)
                    self.assertEqual(rebuilt['preview'], row['preview'])
                    self.assertEqual(rebuilt['title'], row['title'])
                else:
                    self.assertEqual(row, rebuilt)

    def test_absolute_or_identifier_only_requests_remain_unresolved(self):
        order = dict(resourceType='MedicationRequest', id='same', status='active')
        event = dict(resourceType='MedicationAdministration', status='completed')
        events = [dict(event, id='a', request=dict(reference='https://other.invalid/MedicationRequest/same')),
                  dict(event, id='b', request=dict(identifier=dict(value='same')))]
        first, *others = build_operations([order, *events])['medication_review']
        self.assertIn('No linked', fields(first)['Linked events'])
        self.assertEqual(len(others), 2)
        self.assertTrue(all('No resolved' in fields(row)['Order link'] for row in others))

    def test_document_clock_is_neither_server_update_nor_service_time(self):
        note = dict(resourceType='DocumentReference', status='current')
        rows = build_operations([
            dict(note, id='a', date='2025-04-01T09:00:00+10:00'),
            dict(resourceType='DiagnosticReport', id='b', issued='2025-04-01T01:00:00Z',
                 effectiveDateTime='2024-01-01T01:00:00Z'),
            dict(note, id='c', meta=dict(lastUpdated='2027-01-01T00:00:00Z')),
            dict(note, id='d', content=[dict(attachment=dict(creation='2025-03-30', data='Ym9keQ=='))]),
        ])['recent_documents']
        self.assertEqual([r['ref'].split('/')[1] for r in rows], ['b', 'a', 'd', 'c'])
        self.assertEqual(fields(rows[2])['Sorted by'], 'Attachment created')
        self.assertEqual(fields(rows[3])['Sorted by'], 'No sortable document time')
        self.assertNotIn('Ym9keQ==', str(rows))

    def test_date_only_interleaves_by_day_without_inventing_a_time(self):
        records = []
        for identity, time in [('old', '2022-03-01T12:00:00Z'), ('day', '2025-07-16'),
                               ('same', '2025-07-17T02:00:00+10:00'), ('later', '2025-07-17T00:01:00Z')]:
            records.extend([
                dict(resourceType='DocumentReference', id=identity,
                     content=[dict(attachment=dict(creation=time))]),
                dict(resourceType='MedicationRequest', id=identity, authoredOn=time),
                dict(resourceType='MedicationAdministration', id=identity, effectiveDateTime=time),
                dict(lab(identity, 1), effectiveDateTime=time),
            ])
        records.append(lab('relative', 20))
        views = build_operations(records)
        for name, kind in [('recent_documents', 'DocumentReference'), ('lab_trends', 'Observation'),
                           ('medication_review', 'MedicationRequest'), ('medication_review', 'MedicationAdministration')]:
            rows = [r for r in views[name] if r['ref'].startswith(kind+'/')]
            expected = ['later', 'same', 'day', 'old'] + (['relative'] if kind == 'Observation' else [])
            self.assertEqual([r['ref'].split('/')[1] for r in rows], expected)
            self.assertIn('order within this day are unknown', fields(rows[2])['Ordering'])
            self.assertNotIn('2025-07-16T', str(rows[2]))

    def test_population_specific_and_multiple_ranges_are_never_flattened_into_universal_bounds(self):
        simple = dict(high=dict(value=9, unit='mmol/L'))
        for ranges in [[simple, dict(low=dict(value=99))], [dict(simple, age=dict(high=dict(value=12)))],
                       [dict(simple, appliesTo=[dict(text='Children')])], [dict(simple, type=dict(text='Therapeutic'))]]:
            record = dict(lab('a', 0), referenceRange=ranges,
                          component=[dict(code=dict(text='Part'), referenceRange=ranges)])
            row, = build_operations([record])['lab_trends']
            self.assertIn('See source', fields(row)['Reference'])
            self.assertIn('See source', fields(row)['Part Reference'])
            self.assertNotIn('9 mmol/L', str(row))
        row, = build_operations([dict(lab('b', 1), referenceRange=[simple])])['lab_trends']
        self.assertEqual(fields(row)['Reference high'], '9 mmol/L')

    def test_relative_clock_zero_qualifiers_and_incompatible_units(self):
        earlier, later, other = lab('a', 0), lab('b', 1), lab('c', 2, 'mg/dL')
        later['extension'] = extensions('/example', dict(observed_hour=1, available_hour=1), 'Recorded')
        text = lab('d', 3)
        text.pop('valueQuantity')
        text.update(valueString='1+', extension=extensions('/example', dict(observed_hour=3, unit='test unit'), 'Recorded'))
        rows = build_operations([earlier, later, other, text])['lab_trends']
        values = {r['ref'].split('/')[1]: fields(r) for r in rows}
        self.assertLess(list(values).index('b'), list(values).index('a'))
        self.assertEqual(values['a']['Observation offset'], '0 h from admission')
        self.assertEqual(values['a']['Availability offset'], '2 h from admission')
        self.assertEqual(values['a']['Result'], '<0 mmol/L')
        self.assertEqual(values['a']['Series'], values['b']['Series'])
        self.assertNotEqual(values['a']['Series'], values['c']['Series'])
        self.assertEqual(values['d']['Result'], '1+')
        self.assertEqual(values['d']['Source unit'], 'test unit')
