"""The same fixed chart must yield the same rows through the browser and scoped tools."""
import copy
import json
from pathlib import Path
import unittest

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.clinical_views import build_views
from clinical_sim.fhir_access import FhirAccess, InfrastructureError, ToolInputError
from clinical_sim.followup import evidence_packet
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.trace_review import TraceError, review, review_directory
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


class ViewAccessTests(unittest.TestCase):
    def setUp(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        self.fixture = fixture
        self.access = FhirAccess(fixture.bundle, fixture.fhir_base)
        self.profile = Profile.load(Path(__file__).resolve().parents[1] / 'config/shared-views.json')

    def test_scoped_pages_match_chart_and_reject_drift(self):
        views = build_views(self.access.chart()['resources'])
        for name, rows in views.items():
            seen = []
            offset = 0
            while offset is not None:
                page = self.access.execute('clinical_view', dict(view=name, offset=offset, limit=1))['view']
                self.assertEqual(page['total'], len(rows))
                seen.extend(page['rows'])
                offset = page['next_offset']
            self.assertEqual(seen, rows)
        for bad in ({'patient': 'another'}, {'offset': -1}, {'limit': True}, {'limit': 11}):
            with self.assertRaises(ToolInputError):
                self.access.execute('clinical_view', dict(view='documentation', **bad))
        note = next(e['resource'] for e in self.fixture.bundle['entry']
                    if e['resource']['resourceType'] == 'DocumentReference')
        note['description'] = 'foreign-marker'
        with self.assertRaises(InfrastructureError):
            self.access.execute('clinical_view', {'view': 'documentation'})
        self.assertNotIn('foreign-marker', repr(self.access.audit))

    def test_directory_receipts_survive_followup_and_upgrade_only_after_read(self):
        engine = ConsultationEngine(self.profile, transport='inprocess')
        ref = 'DocumentReference/fixture-note'
        events = []
        log = RunLog(self.fixture.temp.name, events.append)
        model = FakeModel([call('clinical_view', dict(view='documentation', offset=1)), answer(f'[{ref}]')])
        config = ModelConfig(api_key='fixture')
        result = engine.run(self.access, config, 'List documents', log, model=model)
        self.assertEqual(result['citations'][ref], 'directory_only')
        self.assertEqual(result['audit']['issues'], {'partial_views': 1})
        self.assertNotIn('NOT EXECUTABLE', json.dumps(model.requests))
        review_directory(log.directory)
        changed = copy.deepcopy(events)
        next(e for e in changed if e['kind'] == 'tool_result')['http'][0]['url'] = 'http://localhost/other'
        with self.assertRaises(TraceError):
            review(changed)
        packet, _, sources = evidence_packet([dict(events=events)], 16000)
        self.assertTrue(packet[0]['partial_page'])
        for read in (False, True):
            log = RunLog(self.fixture.temp.name)
            log.emit('workspace_context', carried_sources=sources)
            calls = [call('fhir_read', dict(resource_type='DocumentReference', id='fixture-note'))] if read else []
            model = FakeModel(calls + [answer(f'[{ref}]')])
            result = engine.run(self.access, config, json.dumps(packet), log, model=model)
            self.assertEqual(result['citations'][ref], 'retrieved' if read else 'directory_only')
            review_directory(log.directory)
