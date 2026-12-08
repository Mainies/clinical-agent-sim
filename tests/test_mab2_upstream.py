"""Optional integration uses pinned upstream code, synthetic tasks and fake HTTP."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from clinical_sim import mab2_upstream as adapter


def fixtures():
    return [
        {
            "id": f"task{family}_{i}",
            "instruction": "Read the chart",
            "context": "At admission",
            "sol": ["private-answer"],
            "eval_MRN": "private-id",
        }
        for family in range(1, 11)
        for i in range(30)
    ]


class PublicInputs(unittest.TestCase):
    def test_allowlist_and_reject_duplicate_ids(self):
        rows = fixtures()
        rows[0]["future_reference"] = "private"
        public = adapter._public_tasks(rows)
        self.assertEqual(set(public[0]), {"id", "instruction", "context"})
        rows[1]["id"] = rows[0]["id"]
        with self.assertRaises(ValueError):
            adapter._public_tasks(rows)


@unittest.skipUnless(os.environ.get("MAB2_CHECKOUT"), "Requires pinned upstream code")
class UpstreamIntegration(unittest.TestCase):
    def load_fixture(self, suite):
        read = Path.read_text

        def substitute(path, *args, **kwargs):
            if path.suffix == ".json" and path.parent.name == "medagentbench":
                return json.dumps(fixtures())
            return read(path, *args, **kwargs)

        with patch.object(Path, "read_text", substitute):
            self.http = Mock()
            return adapter.load(
                Path(os.environ["MAB2_CHECKOUT"]), suite, http=self.http
            )

    def test_legacy_answer_and_unavailable_patient(self):
        _, tasks, tools, grade = self.load_fixture("original")
        self.assertNotIn("calculator", tools)
        self.assertEqual(tools["finish"].json_schema()["name"], "finish")
        finish = [{"type": "finish", "value": ["private-answer"]}]
        get = self.http.get
        get.return_value.json.return_value = {"entry": []}
        with self.assertRaises(RuntimeError):
            grade(tasks[0], finish)
        get.return_value.json.return_value = {
            "entry": [{"resource": {"resourceType": "Patient", "id": "private-id"}}]
        }
        self.assertTrue(grade(tasks[0], finish))
        self.assertFalse(grade(tasks[0], [{"type": "finish", "value": []}]))
        with self.assertRaises(ValueError):
            grade(tasks[0], [])

    def test_new_rule_reads_chart_and_requires_order(self):
        _, tasks, _, grade = self.load_fixture("new")
        patient = Mock()
        patient.json.return_value = {
            "entry": [{"resource": {"resourceType": "Patient", "id": "private-id"}}]
        }
        empty = Mock(
            status_code=200, headers={}, text='{"resourceType":"Bundle","entry":[]}'
        )
        get = self.http.get
        get.side_effect = [patient, empty]
        self.assertFalse(grade(tasks[0], [{"type": "finish", "value": [-1]}]))
        self.assertIn("/fhir/Procedure?", get.call_args.args[0])
        get.side_effect = [patient, empty]
        order = {
            "resourceType": "ServiceRequest",
            "status": "active",
            "intent": "order",
            "subject": {"reference": "Patient/private-id"},
            "code": {"coding": [{"code": "74177"}]},
            "note": {"text": "renal mass follow-up"},
        }
        trace = [
            {
                "type": "tool_call",
                "name": "fhir_service_request_create",
                "call_id": "order",
                "arguments": order,
            },
            {"type": "tool_output", "call_id": "order", "output": {"simulated": True}},
            {
                "type": "tool_call",
                "name": "finish",
                "call_id": "done",
                "arguments": {"value": [-1]},
            },
            {"type": "tool_output", "call_id": "done", "output": [-1]},
            {"type": "finish", "value": [-1]},
        ]
        self.assertTrue(grade(tasks[0], trace))

    def test_tool_uses_injected_transport_and_single_slash(self):
        _, _, tools, _ = self.load_fixture("new")
        tool = tools["patient_search"]
        args = tool.input_schema.model_validate(
            {"identifier": "example", "birthdate": None, "family": None, "given": None}
        )
        self.http.get.return_value.json.return_value = {"entry": []}
        self.assertEqual(tool(args), {"entry": []})
        self.http.get.assert_called_once_with(
            "http://localhost:8080/fhir/Patient", params={"identifier": "example"}
        )

    def test_both_pilots_from_cli_with_synthetic_services(self):
        """Exercise all 20 rules, including the no-read diagnostic, offline."""
        from contextlib import redirect_stdout
        from tempfile import TemporaryDirectory

        import requests

        from clinical_sim import mab2

        read = Path.read_text

        def substitute(path, *args, **kwargs):
            if path.suffix == ".json" and path.parent.name == "medagentbench":
                return json.dumps(fixtures())
            return read(path, *args, **kwargs)

        context = 16384
        model_id = "fixture"
        payloads = []
        def wire(request, **kwargs):
            if request.url.endswith("/models"):
                body = {"data": [{"id": model_id, "max_model_len": context}]}
            elif request.url.endswith("/chat/completions"):
                messages = json.loads(request.body)["messages"]
                self.assertNotIn("private-id", request.body.decode())
                self.assertNotIn("private-answer", request.body.decode())
                probe = messages[0]["role"] == "user"
                if not probe:
                    payloads.append(json.loads(request.body))
                calc = probe and len(messages) == 1
                args = (
                    {"expression": "730+1"}
                    if calc
                    else {"value": [731 if probe else -1]}
                )
                fn = {
                    "name": "calculator" if calc else "finish",
                    "arguments": json.dumps(args),
                }
                call = {"id": "fixture", "type": "function", "function": fn}
                body = {"choices": [{"message": {"tool_calls": [call]}}]}
                payload = json.loads(request.body)
                if payload["chat_template_kwargs"]["enable_thinking"]:
                    body["choices"][0]["message"]["reasoning"] = "synthetic-private-marker"
                body["usage"] = dict(prompt_tokens=100+sum(len(m.get("reasoning","")) for m in messages),
                                     completion_tokens=17)
            else:
                self.assertEqual(request.method, "GET")
                patient = {
                    "resourceType": "Patient",
                    "id": "private-id",
                    "birthDate": "1970-01-01",
                }
                entries = [{"resource": patient}] if "/Patient?" in request.url else []
                body = {
                    "resourceType": "Bundle",
                    "entry": entries,
                    "total": len(entries),
                }
            response = requests.Response()
            response.status_code = 200
            response.headers["Content-Type"] = "application/json"
            response._content = json.dumps(body).encode()
            return response

        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "benchmarks").mkdir()
            (root / "benchmarks/MedAgentBenchV2").symlink_to(
                Path(os.environ["MAB2_CHECKOUT"]).resolve()
            )
            for suite in ("original", "new"):
                argv = [
                    "mab2",
                    "--root",
                    tmp,
                    "compare" if suite == "new" else "run",
                    "--model",
                    "fixture",
                    "--suite",
                    suite,
                ]
                with (
                    patch("sys.argv", argv),
                    patch.object(Path, "read_text", substitute),
                    patch.object(
                        requests.adapters.HTTPAdapter, "send", side_effect=wire
                    ),
                    redirect_stdout(None),
                ):
                    self.assertEqual(mab2.main(), 0)
            summaries = list((root / "runs/mab2").rglob("summary.json"))
            self.assertEqual(len(summaries), 4)
            comparison = json.loads(
                next((root / "runs/mab2").glob("*/comparison.json")).read_text()
            )
            for pair in comparison["comparisons"].values():
                self.assertEqual(pair["paired"], 10)
                self.assertEqual(pair["delta_percentage_points"], 0)
            for path in summaries:
                summary = json.loads(path.read_text())
                self.assertEqual(len(summary["families"]), 10)
                self.assertEqual(
                    sum(summary["passes_without_reads"].values()),
                    summary["totals"]["pass"],
                )
                if (
                    json.loads(path.with_name("manifest.json").read_text())["suite"]
                    == "new"
                ):
                    self.assertEqual(
                        set(summary["passes_without_reads"]),
                        {f"task{i}" for i in range(4, 9)},
                    )
            with (
                patch("sys.argv", ["mab2", "--root", tmp, "report"]),
                patch.object(Path, "read_text", substitute),
                patch.object(requests.adapters.HTTPAdapter, "send") as network,
                patch("builtins.print") as output,
            ):
                mab2.main()
                network.assert_not_called()
                self.assertIn("Recorded", str(output.call_args))
                self.assertNotIn("private-id", str(output.call_args_list))

            # Drive all five cells through the real CLI, upstream grader and MCP.
            # Only the HTTP endpoints and model server restart are simulated.
            from clinical_sim.mab2_sweep import CELLS, SERIAL
            from clinical_sim.mab2_reader import collect
            model_id = "google/medgemma-2-26B-A4B-it"
            payloads.clear()

            def restart(command, *, env, check):
                nonlocal context
                self.assertEqual(command[-1], "serve")
                context = int(env["MEDGEMMA_CONTEXT"])

            from types import SimpleNamespace
            with (
                patch("sys.argv", ["mab2","--root",tmp,"sweep","--manage-server"]),
                patch.object(Path,"read_text",substitute),
                patch.object(requests.adapters.HTTPAdapter,"send",side_effect=wire),
                patch("clinical_sim.mab2_sweep.subprocess", SimpleNamespace(run=restart)),
                redirect_stdout(None),
            ):
                self.assertEqual(mab2.main(), 0)
            parent = next((root/"runs/mab2").glob("*/sweep.json")).parent
            self.assertEqual(len(payloads), 50)
            for i,(label,limit,cap,variant) in enumerate(CELLS):
                manifest = json.loads((parent/label/"manifest.json").read_text())
                self.assertEqual(manifest["context_limit"], limit)
                self.assertEqual(manifest["max_tokens"], cap)
                self.assertEqual(manifest["arm"], "mcp-flat")
                for payload in payloads[i*10:i*10+10]:
                    self.assertEqual(payload["max_tokens"],cap)
                    self.assertEqual(payload["messages"][0]["content"] == SERIAL,variant=="serial-v1")
            data = collect([parent/c[0] for c in CELLS])
            self.assertEqual(len(data["rows"]),10)
            self.assertTrue(all(len(r["arms"])==5 for r in data["rows"]))
            self.assertNotIn("private-answer",json.dumps(data))
            contrasts = json.loads((parent/"contrasts.json").read_text())
            self.assertTrue(all(v["paired"]==10 for v in contrasts.values()))

            from clinical_sim.mab2_budget import BUDGETS
            def budget(*extra):
                argv = ["mab2","--root",tmp,"sweep","--manage-server","--budget",*extra]
                with (
                    patch("sys.argv",argv),
                    patch.object(Path,"read_text",substitute),
                    patch.object(requests.adapters.HTTPAdapter,"send",side_effect=wire),
                    patch("clinical_sim.mab2_sweep.subprocess",SimpleNamespace(run=restart)),
                    redirect_stdout(None),
                ):
                    self.assertEqual(mab2.main(),0)

            payloads.clear()
            budget()
            directory, = [p.parent for p in (root/"runs/mab2").glob("*/sweep.json") if p.parent!=parent]
            self.assertEqual(len(payloads),80)
            for i,(label,limit,cap,thinking) in enumerate(BUDGETS):
                path = directory/label
                manifest = json.loads((path/"manifest.json").read_text())
                self.assertEqual((manifest["context_limit"],manifest["max_tokens"],manifest["thinking"]),
                                 (limit,cap,thinking))
                self.assertNotIn("synthetic-private-marker",(path/"episodes.jsonl").read_text())
                for payload in payloads[i*10:i*10+10]:
                    self.assertEqual(payload["chat_template_kwargs"]["enable_thinking"],thinking)
                    self.assertEqual(payload["max_tokens"],cap)
                    self.assertEqual(payload["messages"][0]["content"],SERIAL)
            data = collect([directory/c[0] for c in BUDGETS])
            self.assertTrue(all(len(r["arms"])==8 for r in data["rows"]))
            log = directory/"think2/episodes.jsonl"
            log.write_bytes(b"".join(log.read_bytes().splitlines(keepends=True)[:7])+b'{"partial":')
            payloads.clear()
            budget("--resume",str(directory))
            self.assertEqual(len(payloads),3)
            self.assertEqual(len(log.read_text().splitlines()),10)
            self.assertEqual(context,131072)

    def test_mcp_search_equivalence_and_bad_nested_argument(self):
        from clinical_sim.mab2 import calculate, schemas_for
        from clinical_sim.mab2_mcp import session

        _, _, tools, _ = self.load_fixture("original")
        self.http.get.return_value.json.return_value = {
            "resourceType": "Bundle",
            "entry": [],
        }
        schemas = schemas_for(tools)
        name = "fhir_observation_search"
        params = {"patient": "synthetic", "code": "K"}
        nested = {"search_params": params, "explanation": "lookup"}
        with session(tools, calculate, schemas, False) as (shown, call):
            self.assertEqual(schemas, shown)
            bad = call(name, {**nested, "search_params": json.dumps(params)})
            self.assertEqual(bad["invalid"], "ValidationError")
            self.http.get.assert_not_called()
            first = call(name, nested)
            self.assertEqual(call("calculator", {"expression": "2+3"})["result"], 5)
        with session(tools, calculate, schemas, True) as (shown, call):
            spec = next(s["function"] for s in shown if s["function"]["name"] == name)
            self.assertEqual(
                set(spec["parameters"]["required"]), {"patient", "code", "explanation"}
            )
            second = call(name, {**params, "explanation": "lookup"})
        self.assertEqual(first, second)
        self.assertEqual(first["arguments"], nested)
        self.assertEqual(self.http.get.call_count, 2)
        self.assertEqual(*self.http.get.call_args_list)
