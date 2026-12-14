"""Scripted chart review through MCP. No patient data, server or hosted model."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.chart_operations import build_operations
from clinical_sim.fhir_access import FhirAccess, InfrastructureError, ToolInputError
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.reference_patient import compile_chart
from clinical_sim.trace_review import TraceError, check_review, check_view, review, review_directory
from test_agent import FakeModel, answer, call


class ReviewAccessTests(unittest.TestCase):
    def setUp(self):
        bundle, _, self.refs = compile_chart()
        self.server = {e['request']['url']: e['resource'] for e in bundle['entry']}

        def read(url, timeout):
            return 200, self.server[url.removeprefix(self.access.base + '/')]

        self.access = FhirAccess(bundle, transport=read)
        base = Profile.load(Path(__file__).resolve().parents[1]/'config/shared-views.json')
        self.assertNotIn('chart_review', base.registry().entries)
        self.profile = replace(base, tools=(*base.tools, 'chart_review'))

    def test_legacy_pages_require_original_checkout_even_for_current_preset(self):
        for operation, check in [('chart_review', check_review), ('clinical_view', check_view)]:
            entry = deepcopy(self.profile.registry().entries[operation])
            entry['output_schema']['properties']['view']['properties']['version']['const'] = '1'
            with self.assertRaisesRegex(TraceError, 'projection version 1.*original checkout'):
                check({'name': operation}, {'capabilities': {operation: entry}})

    def test_page_parity_filters_and_scope(self):
        for name, expected in build_operations(self.server.values()).items():
            actual, offset = [], 0
            while offset is not None:
                result = self.access.execute('chart_review', dict(view=name, offset=offset, limit=3))
                actual.extend(result['view']['rows'])
                offset = result['view']['next_offset']
            self.assertEqual(actual, expected)
        for query, count in [('  cReAtiNinE ', 8), ('.*', 0)]:
            result = self.access.execute('chart_review', dict(view='lab_trends', query=query))
            self.assertEqual(result['view']['total'], count)
        previous = len(self.access.audit)
        with self.assertRaises(ToolInputError):
            self.access.execute('chart_review', dict(view='lab_trends', patient='other'))
        self.assertEqual(previous, len(self.access.audit))

    def test_drift_in_preview_event_blocks_order_summary(self):
        self.server[self.refs['m5-1']]['status'] = 'completed'
        with self.assertRaises(InfrastructureError):
            self.access.execute('chart_review', dict(view='medication_review', query='metformin', limit=1))

    def test_directory_and_support_reads_are_not_full_evidence(self):
        model = FakeModel([
            call('chart_review', dict(view='recent_documents', limit=1)),
            call('chart_review', dict(view='recent_documents', query='ultrasound')),
            call('chart_review', dict(view='medication_review', query='metformin', limit=1)),
            answer(' '.join('[' + self.refs[key] + ']' for key in ('n9', 'o5', 'm5-0'))),
        ])
        events = []
        with TemporaryDirectory() as folder:
            log = RunLog(folder, events.append)
            result = ConsultationEngine(self.profile, transport='inprocess').run(
                self.access, ModelConfig(api_key='fixture'), 'Review the chart', log, model=model)
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['citations'], {self.refs['n9']: 'directory_only',
                                                   self.refs['o5']: 'view_only',
                                                   self.refs['m5-0']: 'chart_only'})
            self.assertEqual(result['audit']['issues'], {'partial_views': 1})
            self.assertEqual(result['audit']['views']['medication_review/metformin'],
                             dict(delivered=1, total=1))
            self.assertEqual(result['audit']['views']['recent_documents/ultrasound'],
                             dict(delivered=1, total=1))
            self.assertIn(self.refs['m5-1'], json.dumps(model.requests))
            self.assertNotIn(self.refs['m5-0'], json.dumps(model.requests[3]['messages'][-1]))
            review_directory(log.directory)

        for mutation in ('missing', 'changed', 'url', 'filter'):
            altered = deepcopy(events)
            event = [e for e in altered if e['kind'] == 'tool_result'][-1]
            if mutation == 'missing':
                event['http'].pop()
            elif mutation == 'changed':
                event['http'][-1]['body']['status'] = 'completed'
            elif mutation == 'url':
                event['http'][-1]['url'] += '-different'
            else:
                event['result']['view']['query'] = 'different'
            with self.assertRaises(TraceError, msg=mutation):
                review(altered)
