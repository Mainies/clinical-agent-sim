"""Exercise the rolling experiment through the serial loop with in-memory transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.trace_review import review_directory
from scripts.study1_retrieval import ARMS, PROFILE, QUESTION, PageReader, evaluate, report, scenario


class RetrievalGridTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def episode(self, count, position, arm):
        rows, truth, target = scenario('example', count, position)
        bundle = {'entry': [{'resource': row} for row in rows]}

        def transport(url, timeout):
            return 200, dict(access.expected[url.removeprefix(access.base + '/')], meta={'versionId': '1'})

        access = FhirAccess(bundle, transport=transport)
        events = []
        log = RunLog(self.root, events.append)
        engine = ConsultationEngine(Profile.load(PROFILE), transport='inprocess')
        result = engine.run(access, ModelConfig(model='scripted-grid'), QUESTION, log, PageReader(*ARMS[arm]))
        self.assertEqual(result['status'], 'completed', result)
        return events, review_directory(log.directory), truth, target

    def test_overlap_and_exact_source_are_counted_within_each_episode(self):
        for arm, reads, repeats in [('broad-10', 21, 9), ('final-10', 11, 1), ('final-4', 5, 1)]:
            with self.subTest(arm=arm):
                events, review, truth, target = self.episode(21, 'early', arm)
                metrics = evaluate(events, review, truth, target)
                self.assertEqual((metrics['outcome'], metrics['reads'], metrics['repeats']), ('found', reads, repeats))
                review['actions'][-1]['evidence_at_answer'] = False
                self.assertEqual(evaluate(events, review, truth, target)['outcome'], 'mismatch')

    def test_absence_requires_exhaustive_coverage_even_when_last_page_is_full(self):
        for count, verdict in [(12, 'absent'), (32, 'absent'), (33, 'incomplete')]:
            with self.subTest(count=count):
                events, review, truth, target = self.episode(count, 'none', 'final-4')
                self.assertEqual(evaluate(events, review, truth, target)['outcome'], verdict)
                if verdict == 'incomplete':
                    events[-1]['result']['answer'] = 'absent'
                    self.assertEqual(evaluate(events, review, truth, target)['outcome'], 'mismatch')

    def test_late_hit_requires_budget_to_open_source(self):
        for count, verdict in [(28, 'found'), (29, 'incomplete')]:
            with self.subTest(count=count):
                self.assertEqual(evaluate(*self.episode(count, 'late', 'final-4'))['outcome'], verdict)

    def test_report_keeps_prior_batches_and_excludes_interrupted_runs(self):
        row = dict(arm='final-4', case='21-late', outcome='found', actions=7, reads=22,
                   repeats=1, visible=21, calls=8, request_bytes=1234, stop='direct_answer', trace='example')
        for run in ['first', 'second', 'unfinished']:
            folder = self.root/run
            folder.mkdir()
            if run != 'unfinished':
                batch = dict(schema=1, run=run, code='abc', suite='abc', rows=[row])
                (folder/'summary.json').write_text(json.dumps(batch))
        report(self.root)
        content = (self.root/'history.md').read_text()
        self.assertLess(content.index('second/summary.json'), content.index('first/summary.json'))
        self.assertNotIn('unfinished', content)
        self.assertIn('second/example/trace.jsonl', content)
