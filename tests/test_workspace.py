import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clinical_sim.agent import ModelConfig
from clinical_sim.app import Workspace
from clinical_sim.convert import make_bundle, project_patient
from test_conversion import fixture


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bundle, _, _ = make_bundle(project_patient(fixture()))
        (self.root / "bundle.json").write_text(json.dumps(bundle))
        with patch.object(ModelConfig, "from_env", return_value=ModelConfig()):
            self.workspace = Workspace(self.root / "bundle.json", runs=self.root / "runs")

    def test_key_is_memory_only_and_can_be_forgotten(self):
        public = self.workspace.configure("synthetic-test-key")
        self.assertTrue(public["configured"])
        self.assertEqual(public["model"], "gpt-6-luna")
        self.assertNotIn("synthetic-test-key", json.dumps(self.workspace.status()))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn("synthetic-test-key", path.read_text())
        self.workspace.forget_key()
        self.assertFalse(self.workspace.status()["model"]["configured"])

    def test_agent_cannot_start_without_key_or_question(self):
        with self.assertRaises(ValueError):
            self.workspace.start("agent", "Question")
        self.workspace.configure("synthetic-test-key")
        with self.assertRaises(ValueError):
            self.workspace.start("agent", "")
        self.assertFalse(self.workspace.runs)

    def test_key_cannot_change_during_active_run(self):
        self.workspace.active = "running"
        with self.assertRaises(ValueError):
            self.workspace.configure("synthetic-test-key")
        with self.assertRaises(ValueError):
            self.workspace.forget_key()


if __name__ == "__main__":
    unittest.main()
