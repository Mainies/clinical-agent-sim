"""Reports are derived from metadata alone, including interrupted runs."""
import unittest

from scripts.gb10_retrieval_report import render


class RetrievalReportTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(trial='example', models={'e4b': dict(id='small', revision='abc'),
                                                   '26b': dict(id='large', revision='def')},
                         live=[], fixed=[])

    def test_support_denominator_and_unscored_statuses(self):
        self.plan['live'] = [dict(chart=i, arm='coverage') for i in range(4)]
        live = []
        for i, supported in enumerate((True, False, None)):
            live.append(dict(chart=i, arm='coverage', size='e4b', path=f'{i}/result.json',
                             events=f'{i}/trace.jsonl', supported=supported, opened=True,
                             status='completed' if supported is not None else 'budget_exhausted',
                             stop='action_limit' if supported is not None else 'budget_exhausted',
                             notice=True, ordered=False, extended=False, covered=2, required=2,
                             actions=8, reads=80, input_tokens=900, output_tokens=None))
        report = render(self.plan, live, [])
        self.assertIn('| e4b | coverage | 3/4 | 2 | 1/2 | 1 | 1 |', report)
        self.assertIn('| 26b | coverage | 0/4 | 0 | — | 0 | 0 |', report)
        self.assertIn('[budget_exhausted](2/result.json) | unscored | — | —', report)
        self.assertIn('[8](0/trace.jsonl)', report)
        self.assertEqual(report, render(self.plan, live[::-1], []))

    def test_fixed_pairs_separate_contrasts_models_and_repeats(self):
        self.plan['fixed'] = [dict(chart=0, contrast=c, repeat=0, arm=arm)
                              for c, arms in enumerate((('baseline', 'coverage'), ('coverage', 'ordered')))
                              for arm in arms]
        fixed = [dict(job, size='e4b', status='completed', path=f'pair {i}.json',
                      response={'content': 'private answer'}) for i, job in enumerate(self.plan['fixed'][:3])]
        report = render(self.plan, [], fixed)
        self.assertIn('[completed](pair%200.json) | [completed](pair%201.json)', report)
        self.assertIn('[completed](pair%202.json) | pending', report)
        self.assertIn('| 26b | 1 | pending | pending |', report)
        self.assertNotIn('private answer', report)
        self.assertNotIn('Autonomous retrieval', report)
