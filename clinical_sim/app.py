"""Local chart viewer and one-question runner. Start with python3 -m clinical_sim.app."""
import argparse
import copy
from .snapshot import load_snapshot
from .rendering import resource_text
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import subprocess
import time
import urllib.parse

from .agent import ModelConfig, QUESTIONS, RunLog, run_connection_check
from .fhir_access import FhirAccess, InfrastructureError, get_json
from .convert import write_json
from .speech import transcribe, SpeechError, MAX_AUDIO_BYTES, AUDIO_TYPES

ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).parent / "static"
DEFAULT_BUNDLE = ROOT / "outputs/ehr-fhir-r4/v0.1-source-only/chart-001/bundle.json"


class Workspace:
    def __init__(self, bundle=DEFAULT_BUNDLE, fhir_base="http://127.0.0.1:8088/fhir", runs=None, cohort=None, engine=None):
        from .graph_runner import ConsultationEngine
        from .harness import Profile
        self.engine = engine or ConsultationEngine(Profile(renderer='compact'))
        self.profile = self.engine.profile
        self.fhir_base = fhir_base
        self.run_root = Path(runs) if runs else ROOT / "runs/workspace"
        self.config = self.profile.configure(ModelConfig.from_env())
        self.lock = threading.RLock()
        self.runs = {}
        self.active = None
        self.catalog = {}
        self.selected_case = None
        if cohort:
            root=Path(cohort).resolve().parent
            catalog=json.loads(Path(cohort).read_text())
            for case in catalog['cases']:
                path=(root/case['bundle']).resolve()
                if root not in path.parents or case['id'] in self.catalog:
                    raise ValueError('Invalid cohort path or duplicate case')
                self.catalog[case['id']]={'id':case['id'],'label':case['label'],'path':path,'sha256':case['bundle_sha256']}
            if not self.catalog: raise ValueError('Empty cohort')
            self.selected_case=next(iter(self.catalog))
            bundle=self.catalog[self.selected_case]['path']
        self._load_bundle(bundle)

    def _load_bundle(self,bundle):
        expected = self.catalog[self.selected_case]['sha256'] if self.selected_case else None
        access, self.bundle_sha256 = load_snapshot(bundle, self.fhir_base, expected)
        self.bundle = access.public_bundle
        self.snapshot_info = access.snapshot_info
        self.patient = access.patient_ref

    def access(self, expected_case=None):
        with self.lock:
            if expected_case is not None and expected_case!=self.selected_case:
                raise ValueError('Selected case changed. Refresh the chart before continuing.')
            return FhirAccess(self.bundle, self.fhir_base, snapshot_info=self.snapshot_info)

    def select_case(self,case_id):
        with self.lock:
            if self.active: raise ValueError('Wait for the active run before changing cases')
            if not isinstance(case_id,str) or case_id not in self.catalog: raise ValueError('Unknown case')
            previous=self.selected_case
            self.selected_case=case_id
            try: self._load_bundle(self.catalog[case_id]['path'])
            except Exception:
                self.selected_case=previous
                raise
            return self.status()

    def status(self):
        limits = self.profile.limits
        with self.lock:
            return {"patient_reference": self.patient, "model": self.config.public(),
                    "agent_runtime": {"orchestrator": "langgraph", "tool_protocol": "mcp", "transport": self.engine.transport},
                    "selected_case":self.selected_case,
                    "cases":[{'id':v['id'],'label':v['label']} for v in self.catalog.values()],
                    "questions": QUESTIONS, "default_task":'summary' if self.snapshot_info else 'differential', "active_run": self.active,
                    "runs": [{"id": identity, "mode": run["mode"], "result": run["result"]}
                             for identity, run in reversed(list(self.runs.items())) if run.get('case_id')==self.selected_case],
                    "renderer": self.profile.renderer,
                    "limits": {"actions": limits.actions, "intermediate_tokens": limits.retrieval_output,
                               "final_tokens": limits.final_output, "wall_seconds": limits.wall_seconds,
                               "context": f"{limits.context_initial:,}–{limits.context_max:,} (estimated)"}}

    def configure(self, key):
        if not isinstance(key, str) or not key.strip() or len(key) > 1024:
            raise ValueError("Enter your OpenAI API key")
        with self.lock:
            if self.active:
                raise ValueError("Wait for the current run before changing the connection")
            # No browser-controlled provider URL: the key only goes to OpenAI.
            if self.config.base_url.rstrip('/') != 'https://api.openai.com/v1':
                raise ValueError('Browser keys are only supported for the OpenAI endpoint')
            self.config = replace(self.config, api_key=key.strip())
            self.config.validate()
            return self.config.public()

    def forget_key(self):
        with self.lock:
            if self.active:
                raise ValueError("Wait for the current run before clearing the key")
            self.config = replace(self.config, api_key="")
            return self.config.public()

    def start(self, mode, question="", expected_case=None):
        if mode not in ("agent", "connection_check"):
            raise ValueError("Unknown run type")
        if mode == "agent" and (not isinstance(question, str) or not 1 <= len(question.strip()) <= 4000):
            raise ValueError("Enter a question of up to 4,000 characters")
        with self.lock:
            if self.active:
                raise ValueError("A run is already in progress")
            if self.catalog and expected_case!=self.selected_case:
                raise ValueError('Selected case changed. Refresh the chart before running.')
            config = self.config
            if mode == "agent":
                config.validate()
            access=self.access(expected_case)
            state = {"mode": mode, "events": [], "result": None,'case_id':self.selected_case}

            def notify(event):
                with self.lock:
                    state["events"].append(event)
                    if event["kind"] == "finished":
                        state["result"] = event["result"]

            log = RunLog(self.run_root, notify)
            write_json(log.directory/'snapshot.public.json',self.bundle)
            log.emit('workspace_context',case_id=self.selected_case,patient=self.patient,
                     bundle_sha256=self.bundle_sha256,snapshot_info=self.snapshot_info,
                     fhir_base=access.base,clinical_score=None)
            self.runs[log.id] = state
            self.active = log.id

        def work():
            try:
                if mode == "agent":
                    self.engine.run(access, config, question.strip(), log)
                else:
                    run_connection_check(access, log)
            except Exception as error:
                # Report a failure rather than leaving the UI perpetually running.
                log.finish(status="infrastructure_failure", mode=mode,
                           error=f"Runner stopped ({type(error).__name__}); no clinical score assigned", clinical_score=None)
            finally:
                with self.lock:
                    self.active = None

        threading.Thread(target=work, daemon=True).start()
        return {"run_id": log.id}

    def events(self, identity, after):
        with self.lock:
            if identity not in self.runs:
                raise KeyError("Unknown run")
            state = self.runs[identity]
            if state.get('case_id')!=self.selected_case:
                raise ValueError('Run belongs to a different selected case')
            return copy.deepcopy({"events": state["events"][after:], "cursor": len(state["events"]),
                                  "result": state["result"], "active": self.active == identity})


def make_handler(workspace):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never put request bodies, questions or credentials in access logs.

        def allowed(self, mutation=False):
            port = self.server.server_address[1]
            origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return False
            if self.headers.get("Origin") and self.headers["Origin"] not in origins:
                return False
            return not mutation or self.headers.get("X-Clinical-Workspace") == "1"

        def send(self, status, body, content_type="application/json"):
            payload = json.dumps(body, ensure_ascii=False).encode() if content_type == "application/json" else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'")
            self.send_header('Permissions-Policy', 'microphone=(self), camera=()')
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if not self.allowed():
                return self.send(403, {"error": "Local workspace access only"})
            parsed = urllib.parse.urlsplit(self.path)
            try:
                if parsed.path == "/api/status":
                    return self.send(200, workspace.status())
                if parsed.path == '/api/record-preview':
                    query = urllib.parse.parse_qs(parsed.query)
                    access = workspace.access(query.get('case_id', [None])[0])
                    record = access.expected[query['ref'][0]]
                    return self.send(200, {'text': resource_text(record)})
                if parsed.path == "/api/chart":
                    expected=urllib.parse.parse_qs(parsed.query).get('case_id',[None])[0]
                    return self.send(200, workspace.access(expected).chart())
                if parsed.path.startswith("/api/runs/"):
                    identity = parsed.path.removeprefix("/api/runs/")
                    after = int(urllib.parse.parse_qs(parsed.query).get("after", ["0"])[0])
                    if after < 0:
                        raise ValueError("Invalid event cursor")
                    return self.send(200, workspace.events(identity, after))
                files = {"/": ("index.html", "text/html; charset=utf-8"),
                         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                         "/voice.js": ("voice.js", "text/javascript; charset=utf-8"),
                         "/style.css": ("style.css", "text/css; charset=utf-8")}
                if parsed.path in files:
                    name, mime = files[parsed.path]
                    return self.send(200, (STATIC / name).read_bytes(), mime)
                return self.send(404, {"error": "Not found"})
            except InfrastructureError as error:
                return self.send(503, {"error": str(error) + ". Chart unavailable; resolve the connection or snapshot issue and refresh."})
            except (ValueError, KeyError):
                return self.send(400, {"error": "Invalid request"})

        def do_POST(self):
            if not self.allowed(mutation=True):
                return self.send(403, {"error": "Use the local workspace page"})
            if self.path == '/api/speech/transcribe':
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    mime = self.headers.get('Content-Type', '')
                    if mime.split(';')[0].strip().lower() not in AUDIO_TYPES or not 0 < size <= MAX_AUDIO_BYTES:
                        return self.send(400, {'error': 'Unsupported audio or recording exceeds 8 MB'})
                    with workspace.lock:
                        key = workspace.config.api_key
                    if not key: return self.send(400, {'error': 'Connect your OpenAI key before recording'})
                    self.connection.settimeout(65)
                    audio = self.rfile.read(size)
                    if len(audio) != size: raise ValueError('Incomplete recording')
                    # No chart, patient identity, transcript or audio is persisted here.
                    return self.send(200, {'text': transcribe(audio, mime, key)})
                except (ValueError, TimeoutError):
                    return self.send(400, {'error': 'Invalid or incomplete recording'})
                except SpeechError as error:
                    return self.send(502, {'error': str(error)})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError("Expected a small JSON request")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                if self.path == "/api/model":
                    return self.send(200, workspace.configure(data.get("api_key")))
                if self.path == "/api/model/forget":
                    return self.send(200, workspace.forget_key())
                if self.path == "/api/runs":
                    return self.send(202, workspace.start(data.get("mode"), data.get("question", ""), data.get('case_id')))
                if self.path == '/api/case':
                    return self.send(200,workspace.select_case(data.get('case_id')))
                return self.send(404, {"error": "Not found"})
            except (ValueError, KeyError) as error:
                return self.send(400, {"error": str(error)})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument('--cohort',type=Path,help='Public cohort.json with isolated chart bundles')
    parser.add_argument('--runs',type=Path,help='Local run-log directory')
    parser.add_argument('--env-file',type=Path,help='Read OPENAI_API_KEY from a local file into memory; never starts a run')
    parser.add_argument("--fhir-base", default="http://127.0.0.1:8088/fhir")
    parser.add_argument("--start-fhir", action="store_true", help="Start the configured local HAPI server if needed")
    parser.add_argument('--profile', type=Path, help='Versioned consultation JSON')
    args = parser.parse_args()
    try:
        from . import graph_runner  # Check dependencies before opening the demo.
    except ImportError:
        parser.error('Agent dependencies are missing. Install requirements.lock.txt in .venv and run .venv/bin/python -m clinical_sim.app')
    owned_fhir = None
    if args.start_fhir:
        if args.fhir_base != "http://127.0.0.1:8088/fhir":
            parser.error("--start-fhir uses the default localhost FHIR server")
        try:
            status, capability = get_json(args.fhir_base + "/metadata", timeout=3)
            if status != 200 or capability.get("fhirVersion") != "4.0.1":
                raise RuntimeError("Port 8088 is occupied by a different service")
        except InfrastructureError:
            runtime = ROOT / ".runtime/fhir-server"
            runtime.mkdir(parents=True, exist_ok=True)
            with (runtime / "workspace-server.log").open("a") as output:
                owned_fhir = subprocess.Popen(["sh", str(ROOT / "scripts/run_fhir_server.sh")], stdout=output, stderr=subprocess.STDOUT)
            print("Starting the local FHIR server…", flush=True)
            try:
                for _ in range(60):
                    if owned_fhir.poll() is not None:
                        raise RuntimeError("FHIR server stopped; inspect .runtime/fhir-server/workspace-server.log")
                    try:
                        status, capability = get_json(args.fhir_base + "/metadata", timeout=2)
                        if status == 200 and capability.get("fhirVersion") == "4.0.1":
                            break
                    except InfrastructureError:
                        pass
                    time.sleep(2)
                else:
                    raise RuntimeError("FHIR server did not become ready within two minutes")
            except BaseException:
                owned_fhir.terminate()
                raise
    from .harness import Profile
    profile = Profile.load(args.profile) if args.profile else Profile(renderer='compact')
    workspace = Workspace(args.bundle, args.fhir_base, args.runs, cohort=args.cohort,
                          engine=graph_runner.ConsultationEngine(profile))
    if args.env_file:
        for line in args.env_file.read_text().splitlines():
            if line.strip().startswith('OPENAI_API_KEY='):
                workspace.configure(line.strip().split('=',1)[1].strip().strip('\"\''))
                break
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(workspace))
    print(f"Clinical workspace: http://127.0.0.1:{args.port}", flush=True)
    print("Paste the OpenAI API key in the local page. It stays in memory; no model runs automatically.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if owned_fhir:
            owned_fhir.terminate()


if __name__ == "__main__":
    main()
