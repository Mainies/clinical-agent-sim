"""Synthetic patient-scoped series. No source files or running server required."""
import json
import unittest
from copy import deepcopy

from clinical_sim import observation_search as series
from clinical_sim.fhir_access import InfrastructureError, ToolInputError


def concept(code, system='urn:local'):
    return {'coding': [{'system': system, 'code': code}]}


def observation(identity, time=None, **changes):
    result = dict(resourceType='Observation', id=identity, code=concept('a'), status='final',
                  valueQuantity=dict(value=0, unit='mg/L', system='http://unitsofmeasure.org', code='mg/L'))
    if time:
        result['effectiveDateTime'] = time
    return {**result, **changes}


class ObservationSearch(unittest.TestCase):
    def test_coded_component_search_preserves_membership_and_comparator(self):
        component = dict(code=concept('a'), valueQuantity=dict(
            value=5, unit='milligrams/L', system='http://unitsofmeasure.org', code='mg/L', comparator='<'))
        panel = observation('panel', code=concept('panel'), component=[
            dict(code=concept('a', 'urn:other'), valueString='unrelated'), component,
            dict(code=concept('a'), dataAbsentReason={'text': 'insufficient sample'}),
        ])
        # Repeated codings and multiple matching components count as one source.
        component['code']['coding'] *= 2
        page = series.search([panel], dict(code='a', system='urn:local'))
        self.assertEqual(page['total'], 1)
        row, = page['rows']
        self.assertEqual(row['matched_paths'], ['Observation.component[1]', 'Observation.component[2]'])
        self.assertEqual(row['ref'], 'Observation/panel')
        self.assertEqual(row['status'], 'final')
        self.assertNotIn('unrelated', str(row))
        for detail in ('<5 milligrams/L', 'mg/L', 'insufficient sample', 'panel'):
            self.assertIn(detail, str(row))
        self.assertEqual(series.search([panel], dict(code='A'))['total'], 0)
        self.assertEqual(series.search([panel], dict(code='a', system='urn:missing'))['total'], 0)

    def test_instant_order_and_ties_ignore_source_order_and_offset(self):
        rows = [observation('early', '2026-01-01T22:59:59.999999Z'),
                observation('b', effectiveInstant='2026-01-02T10:00:00+11:00'),
                observation('a', '2026-01-01T23:00:00Z'),
                observation('late', '2026-01-01T23:01:00Z')]
        query = dict(code='a', start='2026-01-01T23:00:00Z', end='2026-01-02T10:01:00+11:00')
        first = series.search(rows, dict(query, limit=1))
        second = series.search(reversed(rows), dict(query, limit=1, offset=first['next_offset']))
        self.assertEqual([p['rows'][0]['ref'] for p in [first, second]], ['Observation/a', 'Observation/b'])
        self.assertTrue(first['tie_after'] and second['tie_before'])
        self.assertFalse(first['tie_before'] or second['tie_after'])
        self.assertIsNone(second['next_offset'])
        self.assertEqual(first['query'], query)
        self.assertEqual(second['query'], query)
        shifted = series.search(rows, dict(query, start_inclusive=False, end_inclusive=True))
        self.assertEqual([r['ref'] for r in shifted['rows']], ['Observation/late'])
        for order, ids in [('desc', ['late', 'a', 'b', 'early']), ('asc', ['early', 'a', 'b', 'late'])]:
            result = series.search(rows, dict(code='a', order=order))
            self.assertEqual([r['ref'] for r in result['rows']], ['Observation/'+i for i in ids])

    def test_undated_and_partial_observations_cannot_become_elapsed_times(self):
        records = [observation('a', '2026-01-01'), observation('b', issued='2026-01-01T09:00:00Z'),
                   observation('c', effectivePeriod={'start': '2026-01-01T09:00:00Z'}),
                   observation('d', '2026-01-01T09:00:00'), observation('e', '2026-01-01T09:00:00.0000001Z'),
                   observation('f', '2026-01-01T09:00:00Z', status='unknown')]
        page = series.search(records, dict(code='a', status='final', start='2026-01-01T00:00:00Z'))
        self.assertFalse(page['rows'])
        self.assertEqual(page['time_uncertain_count'], 5)
        self.assertEqual(page['status_uncertain_count'], 1)
        all_rows = series.search(records, dict(code='a'))
        self.assertEqual(all_rows['total'], 6)
        self.assertEqual(all_rows['rows'][0]['ref'], 'Observation/f')
        self.assertIn('Issued', str(all_rows['rows'][2]))
        self.assertIn('Effective start', str(all_rows['rows'][3]))
        self.assertFalse(series.search(records, dict(code='a', offset=1, limit=1))['tie_after'])

    def test_index_replay_checks_page_without_exposing_other_resources(self):
        rows = [observation(str(i), valueString='value-'+str(i)) for i in range(12)]
        for record in rows:
            del record['valueQuantity']
        index = json.loads(json.dumps(series.index_for([*rows, {'resourceType': 'Patient', 'id': 'x'}])))
        self.assertNotIn('value-', str(index))
        self.assertEqual(series.index_for(reversed(rows)), index)
        page, reads = series.select(index, {'code': 'a'})
        self.assertEqual(len(reads), 10)
        self.assertEqual(page['next_offset'], 10)
        data = {'Observation/'+r['id']: r for r in rows}
        returned = [dict(data[k], meta={'versionId': '7'}) for k in reads]
        result = series.page_result(page, returned)
        self.assertEqual([source['reference'] for source in result['sources']], reads)
        self.assertEqual(result['view'], series.search([dict(r, meta={'versionId': '7'}) for r in rows], {'code': 'a'}))
        self.assertEqual(result['view']['rows'][0]['version'], '7')
        self.assertNotIn('sha256', str(result['view']))
        changed = deepcopy(returned)
        changed[0]['valueString'] = 'edited'
        for wrong in [changed, returned[::-1], returned[:-1], [*returned, returned[0]]]:
            with self.assertRaises(InfrastructureError):
                series.page_result(page, wrong)
        with self.assertRaises(ValueError):
            series.index_for([*rows, rows[0]])

    def test_reject_ambiguous_search_inputs(self):
        for change in [dict(code=' '), dict(system=''), dict(code='a\n'), dict(system='urn:local\n'),
                       dict(code=None), dict(order='newest'),
                       dict(patient='x'), dict(limit=11), dict(limit=True), dict(offset=1),
                       dict(start='2026-01-01'), dict(end='2026-01-01T06:00:00+11:70'),
                       dict(start='2026-01-01T08:00:00Z', end='2026-01-01T07:00:00Z'),
                       dict(end_inclusive=True), dict(status='completedd')]:
            with self.subTest(change=change), self.assertRaises(ToolInputError):
                series.search([], {'code': 'a', **change})

    def test_versioned_panel_replay_does_not_reorder_component_paths(self):
        panel = observation('x', meta={'versionId': '3'}, component=[
            dict(code=concept('a'), valueString=str(i)) for i in range(12)])
        original = series.search([panel], {'code': 'a'})
        index = json.loads(json.dumps(series.index_for([panel]), sort_keys=True))
        page, _ = series.select(index, {'code': 'a'})
        replayed = series.page_result(page, [panel])['view']
        self.assertEqual(replayed, original)
        row, = replayed['rows']
        self.assertEqual(row['matched_paths'][-1], 'Observation.component[11]')
        for wrong in [{}, dict(panel, meta={'versionId': '4'})]:
            with self.assertRaises(InfrastructureError):
                series.page_result(page, [wrong])
