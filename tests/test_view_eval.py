"""Reusable development sets. No patient datasets, network or credentials."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.view_eval import (ROOT, build, candidates, exercise, read, release_source, review_item,
                                    source, write)
from test_agent import FakeModel, answer, call


class ViewEvaluationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'suite'
        build('synthetic', self.folder)
        self.manifest, self.questions = candidates(self.folder)

    def test_frozen_generation_and_candidate_boundary(self):
        second = self.root / 'copy'
        build('synthetic', second)
        self.assertEqual(self.manifest, read(second / 'manifest.json'))
        self.assertEqual(len(self.questions), 6)
        for item in self.questions.values():
            self.assertEqual(set(item), {'id', 'chart', 'task', 'question'})
        with self.assertRaises(FileExistsError):
            build('synthetic', second)
        (second / 'private/references.json').unlink()
        self.assertEqual(self.questions, candidates(second)[1])
        write(second / 'questions.json', [])
        with self.assertRaises(ValueError):
            candidates(second)

    def test_legacy_scope_is_reconstructed_without_relaxing_pins_or_host_policy(self):
        chart = 'example-a'
        def publication(*args):
            access, pin = source(*args)
            access.snapshot_info['documentation_policy'] = 'Newly exposed metadata'
            access.chart_only = True
            return access, pin

        with patch('clinical_sim.view_eval.source', side_effect=publication):
            with self.assertRaisesRegex(ValueError, 'public scope'):
                release_source(self.folder, self.manifest, chart)
            del self.manifest['scope_version']
            access, _ = release_source(self.folder, self.manifest, chart)
            self.assertTrue(access.chart_only)
            self.assertNotIn('documentation_policy', access.snapshot_info)
            self.manifest['snapshots'][chart]['scope']['task_policy'] = 'Changed'
            with self.assertRaisesRegex(ValueError, 'public scope'):
                release_source(self.folder, self.manifest, chart)

    def test_navigation_provider_survives_cli_module_identity(self):
        # As with python -m, execute the module under a different name.
        cli = runpy.run_path(str(ROOT / 'clinical_sim/view_eval.py'),
                             run_name='clinical_sim._cli_test')
        def restricted_access(*args):
            access, pin = release_source(*args)
            access.chart_only = True
            return access, pin

        with patch.dict(cli['exercise'].__globals__, release_source=restricted_access):
            reports = cli['exercise'](self.folder, self.root / 'restricted')
        self.assertTrue(all(r['navigation_verified'] for r in reports))

    def test_script_handles_absence_ambiguity_and_documents(self):
        reports = {r['item']: r for r in exercise(self.folder, self.root / 'runs')}
        self.assertTrue(all(r['navigation_verified'] and r['clinical_score'] is None for r in reports.values()))
        docs = reports['example-a.documentation']['evidence']
        self.assertEqual(len(docs['inline_text_in_answer_request']), 2)
        self.assertEqual(reports['example-a.presentation']['evidence']['anchor_count'], 2)
        med = reports['example-a.medication_administration']['evidence']
        self.assertEqual((med['inventory_represented'], med['anchor_count']), (3, 1))
        empty = reports['example-b.documentation']['evidence']
        self.assertTrue(empty['empty_view_delivered'])
        self.assertIsNone(empty['reference_citation_recall'])

    def consult(self, responses, broken=False):
        access, _ = source('synthetic', 'example-a')
        def transport(url, timeout):
            if broken:
                return 503, {}
            if '/DocumentReference?' in url:
                docs = [dict(resource=r) for ref, r in access.expected.items() if ref.startswith('DocumentReference/')]
                return 200, dict(resourceType='Bundle', type='searchset', entry=docs)
            return 200, access.expected[url.split('/fhir/')[1]]
        access.transport = transport
        log = RunLog(self.root)
        profile = Profile.load(ROOT / 'config/shared-views.json')
        engine = ConsultationEngine(profile, transport='inprocess')
        engine.run(access, ModelConfig(api_key='fixture'), self.questions['example-a.documentation']['question'],
                   log, model=FakeModel(responses))
        return log.directory

    def test_directory_citations_are_separate_from_delivered_document_text(self):
        directory = call('clinical_view', {'view': 'documentation'})
        citations = answer('[DocumentReference/example-a-note] [DiagnosticReport/example-a-report]')
        run = self.consult([directory, citations])
        report = review_item(self.folder, 'example-a.documentation', run)
        self.assertEqual(report['evidence']['reference_citation_recall'], 1)
        self.assertEqual(report['evidence']['inline_text_delivered'], [])
        self.assertIsNone(report['clinical_score'])
        search = call('fhir_search', {'resource_type': 'DocumentReference', 'params': {'patient': 'Patient/example-a'}})
        run = self.consult([search, citations])
        evidence = review_item(self.folder, 'example-a.documentation', run)['evidence']
        self.assertEqual(evidence['inline_text_delivered'], ['DocumentReference/example-a-note'])
        self.assertEqual(evidence['direct_reads'], [])

    def test_rejected_flat_search_can_be_repaired_without_expanding_scope(self):
        flat = call('fhir_search', {'resource_type': 'DocumentReference', 'patient': 'untrusted-marker'})
        wrong = call('fhir_search', {'resource_type': 'DocumentReference', 'params': {'patient': 'other'}})
        valid = call('fhir_search', {'resource_type': 'DocumentReference', 'params': {'patient': 'Patient/example-a'}})
        run = self.consult([flat, wrong, valid, answer()])
        events = list(map(json.loads, (run / 'trace.jsonl').read_text().splitlines()))
        attempts = [e for e in events if e['kind'] == 'tool_result']
        self.assertEqual([e['outcome'] for e in attempts], ['input_error', 'input_error', 'success'])
        self.assertEqual([len(e['http']) for e in attempts], [0, 0, 1])
        hint = attempts[0]['result']['tool_error']
        self.assertIn('"params"', hint)
        self.assertNotIn('untrusted-marker', hint)
        requests = [e['payload'] for e in events if e['kind'] == 'model_request']
        self.assertIn('params', requests[1]['messages'][-1]['content'])
        report = review_item(self.folder, 'example-a.documentation', run)
        self.assertEqual(report['evidence']['inline_text_delivered'], ['DocumentReference/example-a-note'])

    def test_unscored_failure_and_tampered_release(self):
        run = self.consult([call('clinical_view', {'view': 'documentation'})], broken=True)
        report = review_item(self.folder, 'example-a.documentation', run)
        self.assertEqual(report['status'], 'infrastructure_failure')
        self.assertIsNone(report['evidence'])
        write(self.folder / 'private/references.json', {})
        with self.assertRaises(ValueError):
            review_item(self.folder, 'example-a.documentation', run)

    def test_reject_cross_task_even_if_recorded_question_changed(self):
        run = self.consult([answer()])
        path = run / 'trace.jsonl'
        events = [json.loads(line) for line in path.read_text().splitlines()]
        start = next(e for e in events if e['kind'] == 'started')
        start['question'] = self.questions['example-a.presentation']['question']
        path.write_text(''.join(json.dumps(e) + '\n' for e in events))
        with self.assertRaises(ValueError):
            review_item(self.folder, 'example-a.presentation', run)
