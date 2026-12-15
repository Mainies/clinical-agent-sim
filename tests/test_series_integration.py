"""One scripted clinical question across the workspace, MCP and offline replay."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.fhir_access import FhirAccess, InfrastructureError
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.trace_review import TraceError, review, review_directory
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


PROFILE = Path(__file__).resolve().parents[1] / 'config' / 'clinical-search.json'
QUERY = dict(code='probe', system='urn:local', order='asc', start='2026-01-01T00:00:00Z')


def series():
    subject = {'reference': 'Patient/example'}
    rows = [dict(resourceType='Patient', id='example')]
    for i in range(12):
        row = dict(resourceType='Observation', id=f'obs-{i:02d}', subject=subject, status='final',
                   code={'text': 'Panel'}, component=[dict(
                       code={'coding': [{'system': 'urn:local', 'code': 'probe'}]},
                       valueQuantity={'value': i, 'comparator': '<', 'unit': 'mg/L'})])
        if i < 11:
            row['effectiveDateTime'] = f'2026-01-01T00:{min(i,9):02d}:00Z'
        rows.append(row)
    return {'resourceType': 'Bundle', 'entry': [{'resource': r} for r in reversed(rows)]}


class SeriesIntegration(unittest.TestCase):
    def setUp(self):
        self.profile = Profile.load(PROFILE)
        self.events = []
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    @unittest.skipUnless(os.environ.get('STUDY1_LIVE_HAPI') == '1', 'requires disposable HAPI')
    def test_live_medication_resolution_and_observation_pages(self):
        from clinical_sim.chart_operations import build_operations
        from clinical_sim.observation_search import search
        from scripts.study1_fhir_probe import challenges, disposable_server, stamp

        rows = challenges('example')
        for row in rows:
            if row['resourceType'] == 'Medication':
                row['code']['text'] = 'StudyAlpha'
            if 'medicationCodeableConcept' in row:
                code = row['medicationCodeableConcept']
                code['text'] = 'StudyAlpha' if code['coding'][0]['code'] == 'a' else 'StudyBeta'
        bundle = {'entry': [{'resource': row} for row in rows]}
        query = dict(code='8310-5', system='http://loinc.org', start=stamp(0), end=stamp(90), order='asc')
        log = RunLog(self.folder.name, self.events.append)
        model = FakeModel([
            call('chart_review', dict(view='medication_events', query='StudyAlpha')),
            call('observation_search', query), call('observation_search', dict(query, offset=10)),
            call('finish_retrieval', {}), answer('[Observation/example-t10] [MedicationAdministration/example-m4]'),
        ])
        with disposable_server() as server:
            server.publish(rows)
            chart = FhirAccess(bundle, server.base).chart()['resources']
            result = ConsultationEngine(self.profile).run(
                FhirAccess(bundle, server.base), ModelConfig(api_key='synthetic'),
                'Review recorded administrations and results.', log, model)
        self.assertEqual(result['status'], 'completed', result)
        medications, first, second = [e['result'] for e in self.events if e['kind'] == 'tool_result']
        matching = [row for row in build_operations(chart)['medication_events'] if row['title'] == 'StudyAlpha']
        self.assertEqual(matching, medications['view']['rows'])
        self.assertEqual(sum(row['status'] == 'completed' for row in matching), 3)
        self.assertEqual(len(medications['support_receipts']), 1)
        self.assertEqual(first['view'], search(chart, query))
        self.assertEqual(first['view']['total'], 23)
        self.assertTrue(first['view']['tie_after'] and second['view']['tie_before'])
        self.assertIn('MedicationAdministration/example-m4', str(model.requests[-1]))
        actions = review_directory(log.directory)['actions']
        self.assertEqual([a['http_reads'] for a in actions], [5, 10, 10])
        self.assertTrue(all(a['evidence_at_answer'] for a in actions))

    def test_replay_verifies_order_coverage_recall_and_display(self):
        access = FhirAccess(series(), transport=lambda url, timeout: (
            200, access.expected[url.removeprefix(access.base + '/')]))
        page_two = dict(QUERY, offset=10, start='2026-01-01T11:00:00+11:00', start_inclusive=True)
        model = FakeModel([call('observation_search', QUERY), call('observation_search', page_two),
                           call('observation_search', page_two), answer('[Observation/obs-10]')])
        log = RunLog(self.folder.name, self.events.append)
        result = ConsultationEngine(self.profile, transport='inprocess').run(
            access, ModelConfig(api_key='synthetic'), 'Review the latest result.', log, model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['citations'], {'Observation/obs-10': 'view_only'})
        self.assertNotIn('partial_views', result['audit']['issues'])
        self.assertEqual(result['audit']['issues']['uncertain_searches'], 1)
        self.assertEqual(list(result['audit']['views'].values()), [dict(delivered=11, total=11)])
        self.assertEqual(len(access.audit), 11)
        self.assertNotIn('obs-11', json.dumps(model.requests))
        self.assertIn('<10 mg/L', model.requests[-1]['messages'][-1]['content'])
        self.assertNotIn('view_index', json.dumps(model.requests))
        first, second, recall = review_directory(log.directory)['actions']
        self.assertTrue(first['page']['tie_after'])
        self.assertEqual(first['page']['time_uncertain_count'], 1)
        self.assertTrue(second['page']['tie_before'])
        self.assertEqual((recall['recalled_from'], recall['http_reads']), (2, 0))
        self.assertTrue(recall['evidence_at_answer'])
        for change in ('url', 'body', 'result', 'index'):
            events = deepcopy(self.events)
            event = next(e for e in events if e['kind'] == 'tool_result')
            if change == 'url':
                event['http'][0]['url'] += '-other'
            elif change == 'body':
                event['http'][0]['body']['component'][0]['valueQuantity']['value'] = 100
            elif change == 'result':
                event['result']['view']['tie_after'] = False
            else:
                next(e for e in events if e['kind'] == 'started')['view_index']['observation_search'].pop(0)
            with self.assertRaises(TraceError, msg=change):
                review(events)

    def test_rejected_search_costs_one_action_and_no_backing_read(self):
        access = FhirAccess(series())
        model = FakeModel([call('observation_search', dict(QUERY, patient='elsewhere')), answer()])
        result = ConsultationEngine(self.profile, transport='inprocess').run(
            access, ModelConfig(api_key='synthetic'), 'What was measured?',
            RunLog(self.folder.name, self.events.append), model)
        self.assertEqual(result['actions'], 1)
        action, = review(self.events)['actions']
        self.assertEqual((action['outcome'], action['http_reads']), ('input_error', 0))
        self.assertFalse(action['evidence_at_answer'])

    def test_clinician_and_stdio_agent_read_same_second_page(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        fixture.bundle = series()
        path = Path(fixture.temp.name) / 'bundle.json'
        path.write_text(json.dumps(fixture.bundle))
        workspace = fixture.workspace
        workspace._load_bundle(path)
        query = dict(QUERY, offset=10)
        def post(case_id=None):
            request = Request(fixture.url+'/api/observations',
                              json.dumps(dict(case_id=case_id, query=query)).encode(),
                              {'Content-Type': 'application/json', 'X-Clinical-Workspace': '1'})
            with urlopen(request, timeout=5) as response:
                return json.load(response)
        with self.assertRaises(HTTPError) as disabled:
            post()
        self.assertEqual(disabled.exception.code, 400)
        workspace.observation_search = True
        with self.assertRaises(HTTPError) as stale:
            post('other-case')
        self.assertEqual(stale.exception.code, 400)
        page = post()
        model = FakeModel([call('observation_search', query), answer()])
        result = ConsultationEngine(self.profile).run(
            workspace.access(), ModelConfig(api_key='synthetic'), 'Review the series.',
            RunLog(self.folder.name, self.events.append), model)
        self.assertEqual(result['status'], 'completed', result)
        observation = next(e for e in self.events if e['kind'] == 'tool_result')
        self.assertEqual(page, observation['result']['view'])
        self.assertEqual(page['rows'][0]['ref'], 'Observation/obs-10')
        self.assertTrue(review(self.events)['actions'][0]['evidence_at_answer'])
        with patch.object(FhirAccess, 'execute', side_effect=InfrastructureError('stale source')):
            with self.assertRaises(HTTPError) as drift:
                post()
        self.assertEqual(drift.exception.code, 503)
