import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from clinical_sim import mab2_au_tasks as tasks

PATIENT = {"resourceType": "Patient", "id": "fixture", "birthDate": "1990-11-14"}
NOW = "2023-11-13T10:15:00+00:00"


def question(number, context=NOW):
    return {"id": f"task{number}_fixture", "mrn": "fixture", "context": context}


def obs(code, value, when=NOW):
    return {
        "resourceType": "Observation",
        "subject": {"reference": "Patient/fixture"},
        "code": {"coding": [{"code": code}]},
        "effectiveDateTime": when,
        "valueQuantity": {"value": value},
    }


def answer(number, *observations, suite="original", context=NOW):
    return tasks.reference_value(
        suite, question(number, context), [PATIENT, *observations]
    )


class InventoryTest(unittest.TestCase):
    def test_inventory_filters_and_pin(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(tasks.mab2, "checkout") as verify,
        ):
            base = Path(root) / "medagentbench_v2/src/MedAgentBench/data/medagentbench"
            base.mkdir(parents=True)
            rows = [
                {
                    "id": f"task{i}_{j}",
                    "instruction": "fixture",
                    "context": NOW,
                    "eval_MRN": "fixture",
                    "sol": "private",
                }
                for i in range(1, 11)
                for j in range(30)
            ]
            data = json.dumps(rows).encode()
            counts = Counter()
            for suite, spec in tasks.SUITES.items():
                path = base / spec[0]
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    tasks.load_tasks(Path(root), suite)
                with patch.dict(tasks.SHA256, {suite: sha256(data).hexdigest()}):
                    items = tasks.load_tasks(Path(root), suite)
                verify.assert_called_with(Path(root), fetch=False)
                for item in items:
                    counts[item["mode"]] += 1
                    self.assertNotIn("sol", item)
                    self.assertEqual(bool(item["mrn"]), item["mode"] == "read_only")
            self.assertEqual(
                counts, {"read_only": 150, "simulated_write": 420, "unsupported": 30}
            )

    def test_age_and_scope(self):
        self.assertEqual(answer(2), [32])
        self.assertEqual(
            tasks.reference_value(
                "original", question(2), [dict(PATIENT, birthDate="1990-11-13")]
            ),
            [33],
        )
        with self.assertRaises(ValueError):
            answer(1)
        with self.assertRaises(ValueError):
            answer(7, dict(obs("GLU", 1), subject={"reference": "Patient/other"}))
        with self.assertRaises(ValueError):
            tasks.reference_value("original", question(2), [PATIENT, PATIENT])

    def test_original_uses_lower_bound_only_and_history_for_latest(self):
        old = obs("GLU", 5, "2020-01-01T00:00:00Z")
        edge = obs("GLU", 8, "2023-11-12T10:15:00Z")
        later = obs("GLU", 12, "2023-11-15T00:00:00Z")
        self.assertEqual(answer(6, edge, later, old, obs("MG", 3)), [10])
        self.assertEqual(answer(7, old), [5])
        self.assertEqual(answer(4, old), [-1])
        with self.assertRaises(ValueError):
            answer(4, obs("MG", 1), obs("MG", 2))
        with self.assertRaises(ValueError):
            answer(4, obs("MG", 1, "2023-01-01"))

    def test_new_uses_both_bounds_and_source_update_time(self):
        samples = [
            dict(obs("HEARTRATE", 60), meta={"lastUpdated": "2025-01-01T00:00:00Z"}),
            obs("HEARTRATE", 80, "2023-11-13T05:15:00+01:00"),
            obs("HEARTRATE", 100, "2023-11-12T22:15:00Z"),
            obs("HEARTRATE", 120, "2023-11-13T10:15:01Z"),
            dict(obs("HEARTRATE", 110), meta={"lastUpdated": "2025-01-01T00:00:01Z"}),
        ]
        self.assertEqual(answer(3, *samples, suite="new"), [70, 80])
        with self.assertRaises(ValueError):
            answer(3, suite="new", context="no clock")
        with self.assertRaises(ValueError):
            answer(3, suite="new", context=f"{NOW} or {NOW}")


@unittest.skipUnless(
    os.environ.get("MAB2_CHECKOUT"), "requires pinned local upstream checkout"
)
class UpstreamTest(unittest.TestCase):
    def test_inventory_and_synthetic_answers_against_released_rules(self):
        root = Path(os.environ["MAB2_CHECKOUT"])
        for suite in tasks.SUITES:
            self.assertEqual(len(tasks.load_tasks(root, suite)), 300)
        src = root / "medagentbench_v2/src"
        with patch.object(sys, "path", [str(src), *sys.path]), patch.dict(sys.modules):
            for name in list(sys.modules):
                if name.split(".")[0] == "medagentbenchevals":
                    del sys.modules[name]
            new_rules = importlib.import_module("medagentbenchevals.new_refsol")
            clocks = Counter()
            for item in tasks.load_tasks(root, "new"):
                if item["mode"] != "read_only":
                    continue
                try:
                    instant = tasks._context_time(item["context"])
                except ValueError:
                    clocks["unresolved"] += 1
                    continue
                self.assertEqual(instant, new_rules.extract_now_from_context(item))
                clocks["matched"] += 1
            self.assertEqual(clocks, {"matched": 29, "unresolved": 1})
            for suite, number, records in [
                ("original", 2, []),
                ("original", 4, [obs("MG", 2)]),
                ("original", 6, [obs("GLU", 5), obs("GLU", 7)]),
                ("original", 7, [obs("GLU", 9)]),
                ("new", 3, [obs("HEARTRATE", 75)]),
                ("new", 3, []),
            ]:
                module = "refsol" if suite == "original" else "new_refsol"
                rules = importlib.import_module(f"medagentbenchevals.{module}")
                self.assertTrue(
                    Path(rules.__file__).resolve().is_relative_to(src.resolve())
                )
                entries = [
                    {"resource": r} for r in ([PATIENT] if number == 2 else records)
                ]
                response = {"data": json.dumps({"entry": entries})}
                case = dict(question(number), eval_MRN="fixture")
                result = SimpleNamespace(
                    history=[], result=json.dumps(answer(number, *records, suite=suite))
                )
                with (
                    patch.object(rules, "send_get_request", return_value=response),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertTrue(
                        getattr(rules, f"task{number}")(case, result, "fixture/")
                    )

    def test_private_ledger_replay(self):
        from scripts import mab2_au_grader as replay

        checkout = Path(os.environ["MAB2_CHECKOUT"])
        rows = []
        for suite, task, row in replay.plan(replay.inventory(checkout), 1):
            if row["status"] == "selected":
                case = question(
                    int(row["family"].removeprefix("task")), task["context"]
                )
                value = tasks.reference_value(suite, case, [PATIENT])
                row["private_reference"] = {"original": value, "adapted": value}
            rows.append(row)

        def search(port, target, timeout):
            entries = (
                [{"resource": PATIENT}] if target.startswith("/fhir/Patient?") else []
            )
            return {"resourceType": "Bundle", "type": "searchset", "entry": entries}

        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(replay, "_get", search),
            patch.object(sys, "path", list(sys.path)),
            patch.dict(sys.modules),
        ):
            run = Path(root)
            (run / "private").mkdir()
            raw = json.dumps(rows).encode()
            ledger = run / "private/tasks.json"
            ledger.write_bytes(raw)
            summary = {
                "commit": replay.PIN,
                "per_family": 1,
                "private_tasks_sha256": replay.sha(raw),
            }
            (run / "summary.json").write_text(json.dumps(summary))
            report = run / "private/grader.md"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    replay.check(checkout, run, 18080, report), {"both_accepted": 5}
                )
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(report.read_text().count("| Accepted |"), 10)
            self.assertEqual(report.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                replay.check(checkout, run, 18080, report)
            ledger.write_bytes(raw + b" ")
            with self.assertRaises(ValueError):
                replay.check(checkout, run, 18080)
