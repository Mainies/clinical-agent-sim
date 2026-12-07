"""The focused menu changes discovery. Task instructions never grant access."""
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from clinical_sim.agent import ModelConfig
from clinical_sim.app import Workspace
from clinical_sim.capabilities import ToolRegistry
from clinical_sim.fhir_access import ToolInputError
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.task_skills import task_profiles
from clinical_sim.trace_review import TraceError, review, review_directory
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture

CONFIG = Path(__file__).resolve().parents[1] / 'config'


class FocusedTests(unittest.TestCase):
    def setUp(self):
        self.profile = Profile.load(CONFIG/'focused.json')

    def test_preset_only_is_enforced_after_transport(self):
        registry = ToolRegistry.restore(json.loads(json.dumps(self.profile.registry().wire())))
        self.assertNotIn('clinical_view', registry.entries)
        self.assertEqual(registry.resolve('presentation', {'offset': 1}),
                         ('clinical_view', {'view': 'presentation', 'offset': 1}))
        for name, args in [('clinical_view', {'view': 'documentation'}),
                           ('presentation', {'view': 'documentation'}),
                           ('chart_review', {'view': 'documentation'})]:
            with self.assertRaises(ToolInputError):
                registry.resolve(name, args)
        with self.assertRaises(ValueError):
            task_profiles(Profile.load(CONFIG/'shared-views.json'), CONFIG/'task-skills.json')

    def test_workspace_routes_explicit_task_and_replays_presentation(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        root = Path(fixture.temp.name)
        model = FakeModel([call('presentation', {}), answer(), answer(), answer()])
        engine = ConsultationEngine(self.profile, provider=lambda config: model)
        with patch.object(ModelConfig, 'from_env', return_value=ModelConfig(api_key='fixture')):
            workspace = Workspace(root/'bundle.json', fixture.fhir_base, root/'runs',
                                  engine=engine, task_skills=CONFIG/'task-skills.json')
        self.assertEqual(workspace.status()['guided_tasks'], ['handoff'])

        def ask(task, parent=None):
            run = workspace.start('agent', 'Same question', parent=parent, task=task)['run_id']
            deadline = time.monotonic() + 20
            while workspace.active and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(review_directory(root/'runs'/run)['status'], 'completed')
            return run

        first = ask('handoff')
        events = [json.loads(line) for line in (root/'runs'/first/'trace.jsonl').read_text().splitlines()]
        events[0]['clinician_task'] = 'summary'
        with self.assertRaisesRegex(TraceError, 'Task selection'):
            review(events)
        ask(None, first)
        ask('summary')
        systems = [request['messages'][0]['content'] for request in model.requests]
        self.assertEqual(['handoff v1' in s for s in systems], [True, True, True, False])
        tools = {t['function']['name'] for t in model.requests[0]['tools']}
        self.assertIn('presentation', tools)
        self.assertNotIn('clinical_view', tools)
        self.assertEqual(model.requests[0]['tools'], model.requests[-1]['tools'])
        with self.assertRaises(ValueError):
            workspace.start('agent', 'Unknown task', task='other')
