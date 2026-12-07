import unittest

from clinical_sim.view_compare import pair_results, profiles, schedule, usage_total


class ComparisonTests(unittest.TestCase):
    def test_luna_key_is_bound_to_openai_and_excluded_from_public_config(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from clinical_sim.view_compare import luna_config

        with TemporaryDirectory() as tmp, patch.dict('os.environ', {
            'CLINICAL_MODEL_BASE_URL': 'http://localhost:11434/v1', 'CLINICAL_MODEL_ID': 'other',
        }):
            path = Path(tmp) / '.env'
            path.write_text('OPENAI_API_KEY="fixture-secret"\n')
            cfg = luna_config(path)
            self.assertEqual((cfg.base_url, cfg.model), ('https://api.openai.com/v1', 'gpt-6-luna'))
            self.assertEqual(cfg.api_key, 'fixture-secret')
            self.assertNotIn('fixture-secret', str(cfg.public()))
            path.write_text('OPENAI_API_KEY=\n')
            with self.assertRaises(ValueError):
                luna_config(path)

    def test_only_shared_arm_offers_view_and_order_alternates(self):
        arms = profiles()
        self.assertNotIn('clinical_view', arms['baseline'].tools)
        self.assertIn('clinical_view', arms['shared'].tools)
        cells = list(schedule(['a', 'b'], 2))
        self.assertEqual([c['arm'] for c in cells[::2]], ['baseline', 'shared', 'shared', 'baseline'])

    def test_failures_missing_pairs_and_different_openings_stay_visible(self):
        cells = list(schedule(['a', 'b', 'c', 'd'], 1))
        rows = [dict(**c, status='completed', opening_sha256='x', common_contract_sha256='v1') for c in cells[:5]]
        rows[3]['opening_sha256'] = 'y'
        rows[4]['status'] = 'infrastructure_failure'
        pairs = pair_results(cells, rows)
        self.assertEqual([p['comparable'] for p in pairs], [True, False, False, False])
        self.assertEqual(pairs[-1]['arms'], {})
        rows[1]['common_contract_sha256'] = 'v2'
        self.assertFalse(pair_results(cells, rows)[0]['comparable'])
        with self.assertRaises(ValueError):
            pair_results(cells, rows[::-1])

    def test_missing_usage_is_unknown_across_provider_formats(self):
        events = [dict(kind='model_response', usage={key: 10}) for key in ('prompt_tokens', 'input_tokens')]
        self.assertEqual(usage_total(events, 'input_tokens', 'prompt_tokens'), 20)
        self.assertIsNone(usage_total(events + [dict(kind='model_failure')], 'input_tokens', 'prompt_tokens'))
        events.append(dict(kind='model_response', usage=None))
        self.assertIsNone(usage_total(events, 'input_tokens', 'prompt_tokens'))

    def test_offline_rebuild_checks_arm_and_preserves_reviewer_file(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from clinical_sim.agent import ModelConfig, RunLog
        from clinical_sim.graph_runner import ConsultationEngine
        from clinical_sim.view_compare import report
        from clinical_sim.view_eval import build, candidates, read, sha, source, write
        from test_agent import FakeModel, answer

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            folder = out / 'release'
            build('synthetic', folder)
            identity = 'example-a.documentation'
            item = candidates(folder)[1][identity]
            cfg = ModelConfig(api_key='fixture')
            arms = profiles()
            cells = list(schedule([identity], 1))
            plan = dict(manifest_sha256=sha(folder / 'manifest.json'), model=cfg.public(),
                        cells=cells, profiles={})
            for cell in cells:
                chart, bundle_hash = source('synthetic', item['chart'])
                log = RunLog(out)
                log.emit('workspace_context', bundle_sha256=bundle_hash)
                engine = ConsultationEngine(arms[cell['arm']], transport='inprocess')
                engine.run(chart, cfg, item['question'], log, model=FakeModel([answer()]))
                events = map(json.loads, (log.directory / 'trace.jsonl').read_text().splitlines())
                plan['profiles'][cell['arm']] = next(e['profile'] for e in events if e['kind'] == 'started')
                with (out / 'runs.jsonl').open('a') as stream:
                    print(json.dumps(dict(**cell, run=log.directory.name)), file=stream)
            write(out / 'plan.json', plan)
            pair, = report(folder, out)
            self.assertTrue(pair['comparable'])
            self.assertEqual(pair['arms']['shared']['evidence']['bodies'], 0)
            path = log.directory / 'review.json'
            write(path, {'notes': 'review in progress'})
            report(folder, out)
            self.assertEqual(read(path)['notes'], 'review in progress')
            index = out / 'runs.jsonl'
            original = index.read_text()
            repeats = list(schedule([identity], 2))
            plan['cells'] = repeats
            write(out / 'plan.json', plan)
            reused = [dict(cell, run=pair['arms'][cell['arm']]['run']) for cell in repeats[2:]]
            index.write_text(original + ''.join(json.dumps(cell) + '\n' for cell in reused))
            with self.assertRaisesRegex(ValueError, 'Unexpected run'):
                report(folder, out)
            index.write_text(original)
            plan['cells'] = cells
            plan['profiles']['shared'] = plan['profiles']['baseline']
            write(out / 'plan.json', plan)
            with self.assertRaises(ValueError):
                report(folder, out)

    def test_strata_keep_empty_inventories_and_failed_pairs_out_of_positive_denominators(self):
        from clinical_sim.view_results import markdown, summarise
        evidence = dict(anchors=2, final=2, cited=1, inventory=2, seen=2, empty_view_delivered=False,
                        empty_search_actions=[], distinct_text=dict(targets=1, in_answer_request=1,
                                                                   other_texts_delivered=0))
        row = dict(status='completed', actions=1, http=2, input_tokens=None, output_tokens=12,
                   calls=2, tool_errors=0, view_attempts=1, evidence=evidence)
        empty = dict(row, evidence=dict(evidence, anchors=0, final=0, cited=0, inventory=0, seen=0,
                                       distinct_text=None, empty_view_delivered=True))
        pairs = [dict(item='positive', comparable=True, arms=dict(baseline=row, shared=row)),
                 dict(item='positive', comparable=False, arms={'baseline': {'status': 'infrastructure_failure'}}),
                 dict(item='empty', comparable=True, arms=dict(baseline=empty, shared=empty))]
        groups = summarise(pairs, {k: {'task': 'documentation'} for k in ('positive', 'empty')},
                           {'positive': {'inventory': ['a', 'b']}, 'empty': {'inventory': []}})
        negative, positive = groups
        self.assertEqual((positive['planned'], positive['paired']), (2, 1))
        self.assertEqual(positive['arms']['shared']['unrun'], 1)
        self.assertEqual(positive['arms']['baseline']['outcomes']['infrastructure_failure'], 1)
        self.assertIsNone(positive['arms']['baseline']['input_tokens'])
        self.assertEqual(negative['arms']['shared']['full_citations'], 0)
        self.assertEqual(negative['arms']['shared']['empty_view'], 1)
        self.assertIn('1/1 target texts', markdown(groups))
