"""Check the GB10 entry point without Docker, a model or patient data."""

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from scripts import gb10_mab2_au as pipeline


class PipelineTest(unittest.TestCase):
    def test_unavailable_server_does_not_consume_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(pipeline, "_get", side_effect=RuntimeError("starting")),
                self.assertRaisesRegex(ValueError, "FHIR ready"),
            ):
                pipeline.prepare(root, root / "capture", root, 8080, False)
            self.assertFalse((root / "capture").exists())

    def test_reviewed_exclusion_is_visible_but_disagreement_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            status = {
                "matched_value": 1,
                "matched_sentinel": 1,
                "reference_unresolved": 1,
            }
            (run / "summary.json").write_text(json.dumps({"status": status}))
            (run / "private").mkdir()
            counts = Counter(both_accepted=2, unresolved=1)

            def fake_check(checkout, run, port, report):
                report.write_text("fixture")
                return counts

            with patch.object(pipeline.mab2_au_grader, "check", side_effect=fake_check):
                pipeline.verify(run, run, 8080)
                pipeline.require_verified(run)
                counts.update(disagreed=1)
                with self.assertRaises(ValueError):
                    pipeline.verify(run, run, 8080)
                with self.assertRaises(ValueError):
                    pipeline.require_verified(run)
                self.assertTrue((run / "private/native-2.md").exists())

    def test_full_resume_uses_separate_pair_and_never_starts_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "runs/mab2-au/full/default"
            (folder / "capture").mkdir(parents=True)
            (folder / "capture/summary.json").write_text("{}")
            args = [
                "entry",
                "--root",
                tmp,
                "run",
                "--full",
                "--resume",
                "--trial",
                "small",
            ]
            with (
                patch("sys.argv", args),
                patch.object(pipeline, "invoke") as call,
                patch("os.umask"),
                patch.object(pipeline, "require_verified"),
            ):
                pipeline.main()
            call.assert_called_once()
            args = call.call_args.args
            self.assertEqual(args[0], "clinical_sim.mab2_trial")
            self.assertEqual(args[args.index("--out") + 1], folder / "trials/small")
            self.assertIn("--resume", args)
