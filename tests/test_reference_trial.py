"""Keep the research contrasts controlled and the clinician and tool paths aligned."""
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from clinical_sim.agent import ModelConfig
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.reference_patient import build, ID
from clinical_sim import reference_trial as trial
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


class ReferenceTrialTests(unittest.TestCase):
    def test_profile_contrasts(self):
        _, shared, review, guided = [
            Profile.load(trial.ROOT / 'config' / (name + '.json')) for name in trial.PROFILES[:4]
        ]
        self.assertEqual(review, replace(shared, tools=shared.tools + ('chart_review',)))
        self.assertEqual(guided.skills[-1].requires, ['chart_review'])
        self.assertEqual(replace(guided, skills=guided.skills[:-1]), review)

    def test_viewer_matches_pages_and_trial_replays_offline(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        root = Path(fixture.temp.name)
        build(root / 'release')
        bundle = root / 'release' / ID / 'bundle.json'
        fixture.bundle = json.loads(bundle.read_text())
        fixture.workspace._load_bundle(bundle)
        status, chart = fixture.chart()
        self.assertEqual(status, 200)
        access = fixture.workspace.access()
        for name, expected in chart['operations'].items():
            rows, offset = [], 0
            while offset is not None:
                page = access.execute('chart_review', dict(view=name, offset=offset))['view']
                rows.extend(page['rows'])
                offset = page['next_offset']
            self.assertEqual(rows, expected)
        model = FakeModel([call('chart_review', dict(view='lab_trends', query='creatinine')),
                           answer('Scripted check only')])
        def engine(profile):
            return ConsultationEngine(profile, provider=lambda config: model, transport='inprocess')

        out = root / 'trial'
        with patch.object(trial, 'BASE', fixture.fhir_base), patch.object(
                trial, 'QUESTIONS', {'renal': trial.QUESTIONS['renal']}), patch.object(
                trial, 'luna_config', return_value=ModelConfig(api_key='fixture')), patch.object(
                trial, 'ConsultationEngine', side_effect=engine):
            trial.run(out, 'chart-review-guided', None, bundle)
        trial.report(out)
        self.assertIn('Scripted check only', (out/'review.md').read_text())
        plan = json.loads((out/'plan.json').read_text())
        plan['questions']['renal'] = 'Changed question'
        (out/'plan.json').write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, 'differs'):
            trial.report(out)
