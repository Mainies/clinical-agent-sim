"""One fictional pathology panel exercised through both chart interfaces."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.chart_operations import build_operations
from clinical_sim.fhir_access import FhirAccess, InfrastructureError
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.navigation import OBSERVATION_CATEGORY
from clinical_sim.review_access import index_for
from clinical_sim.trace_review import TraceError, check_review, review_directory
from test_agent import FakeModel, answer, call

ROOT = Path(__file__).resolve().parents[1]
QUERY = dict(view='lab_trends', query='panel', limit=1)


class PanelTests(unittest.TestCase):
    def setUp(self):
        observation = dict(resourceType='Observation', status='final', subject={'reference': 'Patient/p'})
        self.panel = dict(observation, id='panel', code={'text': 'Example panel'},
                          category=[{'coding': [dict(system=OBSERVATION_CATEGORY, code='laboratory')]}],
                          hasMember=[{'reference': 'Observation/member'},
                                     {'reference': 'Observation/unpublished'},
                                     {'identifier': {'value': 'unmatched'}},
                                     {'reference': 'https://example.invalid/Observation/member'},
                                     {'reference': 'Observation/member/_history/1'},
                                     {'reference': 'Observation/panel'}])
        self.member = dict(observation, id='member', code={'text': 'Example result'},
                           valueString='fixture-result-only', status='corrected')
        self.records = [{'resourceType': 'Patient', 'id': 'p'}, self.panel, self.member]
        self.bundle = {'resourceType': 'Bundle', 'entry': [{'resource': r} for r in self.records]}
        self.reads = []

        def read(url, timeout):
            ref = url.removeprefix(self.access.base + '/')
            self.reads.append(ref)
            return 200, next(r for r in self.records if r['resourceType'] + '/' + r['id'] == ref)

        self.access = FhirAccess(self.bundle, transport=read)

    def test_only_direct_resolved_members_are_read(self):
        original = deepcopy(self.records)
        page = self.access.execute('chart_review', QUERY)
        self.assertEqual(self.records, original)
        self.assertEqual(self.reads, ['Observation/panel', 'Observation/member'])
        self.assertEqual(page['view']['rows'], build_operations(self.records)['lab_trends'])
        items = page['view']['rows'][0]['panel_members']['items']
        self.assertEqual(items[0], {'ref': 'Observation/member'})
        self.assertEqual([m['unavailable'] for m in items[1:]], [
            'Observation unavailable in this chart', 'No literal reference supplied',
            'Unsupported reference format or resource type', 'Unsupported reference format or resource type',
            'Panel references itself'])
        self.assertNotIn('unpublished', json.dumps(page))
        self.assertEqual([r['reference'] for r in page['support_receipts']], ['Observation/member'])

    def test_changed_member_and_foreign_patient_fail_closed(self):
        self.member['status'] = 'cancelled'
        with self.assertRaises(InfrastructureError):
            self.access.execute('chart_review', QUERY)
        self.member['subject'] = {'reference': 'Patient/other'}
        with self.assertRaisesRegex(ValueError, 'foreign patient'):
            FhirAccess(self.bundle)

    def test_historical_panel_replays_only_under_its_recorded_schema(self):
        # Build the old index and response independently of replay. V2 read
        # the parent with hasMember intact but never projected the links.
        index = index_for(self.records)
        item = index['lab_trends'][0]
        item['row'].pop('panel_members')
        item['dependencies'] = []
        result = self.access.execute('chart_review', QUERY)
        result['view'].update(version='2', rows=[deepcopy(item['row'])])
        result['support_receipts'] = []
        entry = deepcopy(Profile.load(ROOT / 'config/focused.json').registry().entries['chart_review'])
        schema = entry['output_schema']['properties']['view']['properties']['version']
        self.assertEqual(schema['const'], '5')
        opening = dict(capabilities={'chart_review': entry}, view_index={'chart_review': index},
                       view_base=self.access.base)
        event = dict(name='chart_review', arguments=QUERY, result=result,
                     http=[dict(method='GET', status=200, url=self.access.base + '/Observation/panel',
                                body=self.panel)])
        schema['const'] = '2'
        check_review(event, opening)
        event['http'][0]['body'] = dict(self.panel, status='cancelled')
        with self.assertRaises(TraceError):
            check_review(event, opening)
        event['http'][0]['body'] = self.panel
        schema['const'] = result['view']['version'] = '3'
        with self.assertRaises(TraceError):
            check_review(event, opening)

    def test_support_read_alone_does_not_credit_member(self):
        model = FakeModel([call('chart_review', QUERY), answer('[Observation/member]')])
        with TemporaryDirectory() as folder:
            log = RunLog(folder, lambda event: None)
            result = ConsultationEngine(Profile.load(ROOT / 'config/focused.json'), transport='inprocess').run(
                self.access, ModelConfig(api_key='fixture'), 'Inspect the panel', log, model=model)
            self.assertEqual(result['citations']['Observation/member'], 'chart_only')
            review_directory(log.directory)

    def test_mcp_link_is_navigation_until_member_is_opened(self):
        profile = Profile.load(ROOT / 'config/focused.json')
        model = FakeModel([
            call('chart_review', QUERY),
            call('fhir_read', dict(resource_type='Observation', id='member')),
            answer('[Observation/member]'),
        ])
        with TemporaryDirectory() as folder:
            log = RunLog(folder, lambda event: None)
            result = ConsultationEngine(profile, transport='inprocess').run(
                self.access, ModelConfig(api_key='fixture'), 'Inspect the panel', log, model=model)
            self.assertEqual(result['status'], 'completed')
            self.assertIn('Observation/member', json.dumps(model.requests[1]))
            self.assertNotIn('fixture-result-only', json.dumps(model.requests[1]))
            self.assertIn('fixture-result-only', json.dumps(model.requests[2]))
            self.assertEqual(result['citations']['Observation/member'], 'retrieved')
            review_directory(log.directory)

    @unittest.skipUnless(shutil.which('node'), 'Node required for browser formatters')
    def test_clinician_can_locate_same_source_and_see_corrected_status(self):
        chart = dict(resources=self.records, operations=build_operations(self.records))
        subprocess.run(['node', '-e', """
          const assert = require('node:assert/strict');
          const f = require('./clinical_sim/static/app.js');
          const chart = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
          const byRef = new Map(f.chartIndex(chart).map(e => [e.ref,e]));
          assert.equal(f.value(byRef.get('Observation/panel').r),'Panel');
          const row = byRef.get('Observation/panel').shared.lab_trends;
          const [link,...unavailable] = f.panelLinks(row, byRef);
          assert.match(link.label,/Example result.*corrected/);
          assert.match(byRef.get(link.ref).detail,/fixture-result-only/);
          assert.equal(unavailable.length,5);
          assert.ok(unavailable.every(m => !m.ref && m.label));
          byRef.delete(link.ref);
          assert.ok(!f.panelLinks(row,byRef)[0].ref);
        """], cwd=ROOT, input=json.dumps(chart), text=True, check=True)
