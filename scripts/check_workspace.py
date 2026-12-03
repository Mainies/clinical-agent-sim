"""Exercise real FHIR retrieval and the Responses transport using a LOCAL fake model.

No OpenAI requests, API keys or clinical assessment. This verifies transport and
tool-loop plumbing, not model quality. Outputs go to ignored runs/.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from clinical_sim.agent import ModelConfig, RunLog, run_agent
from clinical_sim.app import Workspace, make_handler
from clinical_sim.fhir_access import FhirAccess


def main():
    bundle = ROOT / "outputs/nejm-fhir-r4/v0.1/case-001/bundle.json"
    access = FhirAccess(bundle)
    calls = []

    class FakeResponses(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(payload)
            if len(calls) == 1:
                name, arguments = "fhir_search", {"resource_type": "DocumentReference", "params": {"patient": access.patient_ref}}
            elif len(calls) == 2:
                name, arguments = "finish_retrieval", {}
            if len(calls) <= 2:
                output = [{"type": "function_call", "call_id": f"call_{len(calls)}", "name": name, "arguments": json.dumps(arguments)}]
            else:
                output = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "LOCAL TRANSPORT FIXTURE: retrieved chart documents successfully. This is not a model-generated clinical assessment."}]}]
            result = {"model": "gpt-6-luna", "status": "completed", "output": output,
                      "usage": {"input_tokens": 0, "output_tokens": 0}}
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeResponses)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    log = RunLog(ROOT / "runs/transport-fixtures")
    try:
        config = ModelConfig(base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        result = run_agent(access, config, "Verify chart retrieval; do not provide clinical advice.", log)
        assert result["status"] == "completed", result
        assert (result["actions"], result["model_calls"]) == (1, 3)
        assert [p["max_output_tokens"] for p in calls] == [512, 512, 1024]
        assert all(p["store"] is False for p in calls)
        assert any(item.get("type") == "function_call_output" for item in calls[-1]["input"])
        assert "tools" not in calls[-1]
    finally:
        fake.shutdown()
        fake.server_close()

    workspace = Workspace(bundle)
    workspace.config = ModelConfig()
    http = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(workspace))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def post(path, body, headers=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            response = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    try:
        assert post("/api/model", {"api_key": "synthetic-key"})[0] == 403
        status, public = post("/api/model", {"api_key": "synthetic-key"}, {"X-Clinical-Workspace": "1"})
        assert status == 200 and public["has_key"] and "synthetic-key" not in json.dumps(public)
        assert post("/api/model/forget", {}, {"X-Clinical-Workspace": "1"})[0] == 200
        assert post("/api/model", {"api_key": "synthetic-key"}, {"X-Clinical-Workspace": "1", "Origin": "https://foreign.example"})[0] == 403
        assert post("/api/runs", {"mode": "agent", "question": "Question"}, {"X-Clinical-Workspace": "1"})[0] == 400
        with urllib.request.urlopen(base + "/api/chart", timeout=20) as response:
            chart = json.load(response)
        assert {f"{r['resourceType']}/{r['id']}" for r in chart['resources']} == set(access.expected)
    finally:
        http.shutdown()
        http.server_close()
    print(json.dumps({"status": "passed", "test": "LOCAL fake Responses provider + real local FHIR + workspace HTTP",
                      "openai_calls": 0, "fixture_run": log.id, "clinical_assessment": False}, indent=2))


if __name__ == "__main__":
    main()
