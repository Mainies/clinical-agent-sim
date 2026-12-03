# Local clinical workspace

See [profiles, CLI and trace interpretation](CONSULTATION_ENGINE.md). The chart viewer, bounded agent runner and OpenAI Responses
adapter are implemented. A real Luna run still requires the user's API key;
automated clinical grading is not implemented.

## Open and use

Open **http://127.0.0.1:8090** when the app is running.

1. Select a patient chart. All 147 charts use Patient details, Clinical findings, Results, Medications and Documentation. Select **View FHIR** or a lab
   name to inspect the underlying resource.
2. Paste the OpenAI API key into the password field and select **Use key**. This
   loads the key without making a model request or validating account access.
3. Select Differential diagnosis, Clinical summary or Clinical handoff; edit the
   question if needed.
4. Select **Send question**. The question and retrieved chart evidence are sent to
   OpenAI's `gpt-6-luna` through the Responses API.
5. Review the answer, resource citations and run activity. **Run details** exposes
   the exact requests/responses. Clinical correctness requires human review.

**Test chart connection without AI** makes three real FHIR searches. It is labelled
as a scripted infrastructure check and generates no clinical assessment.

The key stays in server memory and is not returned to the browser, written to a
file, or included in traces. The password field clears after submission. **Forget
key** clears the server's copy. Restarting the app clears keys entered through the
page. Environment-supplied keys are read again at process startup.

## Voice input

In **Ask assistant**, select **Record question**, allow microphone access, then
select **Stop and transcribe**. Review and edit the transcript, select **Use as
question**, then **Send question**. Transcription never starts an agent run.
MIMIC is included in the same EHR at **http://127.0.0.1:8090**.

Speech uses a separate `/api/speech/transcribe` endpoint and OpenAI's
`gpt-4o-mini-transcribe`. It receives the recording without chart context. Audio
is held in memory and is not saved locally. Recording stops after 60 seconds;
uploads are limited to 8 MB. Cancel or changing patients discards pending speech
input. Typing remains available if microphone access is unavailable.

**Read aloud** uses an installed English browser voice when available. It is
separate from transcription and the clinical agent.

Verification: 54 Python tests and 17 JavaScript tests passed. A synthetic spoken
question was transcribed through the running MIMIC app and OpenAI without starting
a clinical run. The browser controls were checked; physical microphone capture
still needs a manual check on the demo machine.

## Start after stopping

From Terminal:

```sh
cd /path/to/clinical-agent-sim
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
.venv/bin/python -m clinical_sim.app --start-fhir --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json
```

This reuses an existing local HAPI server or starts the downloaded server with its
persistent database. Wait for `Clinical workspace: http://127.0.0.1:8090`, then open
that address. Keep the terminal running. Ctrl-C stops the app and any HAPI process
it started, but does not stop a HAPI server that was already running.

The converted/imported case and downloaded software must already exist; this
command does not download, convert or import anything. See [LOCAL_FHIR.md](LOCAL_FHIR.md)
for setup. For just the app against an already-running FHIR server:

```sh
.venv/bin/python -m clinical_sim.app --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json
```

Both services bind only to localhost. The HAPI port is a local setup endpoint with
write access; the model receives only the runner's read-only tools and has no direct
HTTP client, filesystem access or server credentials.

## LangGraph and MCP

The default `run_agent` uses LangGraph 1.2.25 and the official MCP Python SDK 2.3.0.
The graph has three nodes: `model`, `chart_tool`, and `final_answer`. Conditional
edges repeat retrieval or end the request. The final node offers no tools.

Each question starts its own MCP subprocess over stdio, using the selected public
chart snapshot. Tools are discovered through MCP; the model selects ordinary
OpenAI function calls and the host forwards them to that session. The four tools
are `fhir_search`, `fhir_read`, `fhir_next_page` and `fhir_capabilities`.
`finish_retrieval` stays a local control signal. `FhirAccess` still enforces patient,
resource and pagination scope before making HTTP requests to HAPI.

The MCP process has an additional action/time allowance, no model API key, no
chart-write tools and no private-reference loader. It exits when the question
finishes. This is a trusted local service, not a sandbox for arbitrary third-party
code. Remote MCP hosting and shared-user authorization are not implemented.

Graph state contains the delivered messages, counters, pending call, context
allowance and answer. No checkpoint or cross-question memory is enabled.
LangSmith tracing is explicitly disabled, including when tracing environment
variables are present; the existing local run log is retained.

The serial baseline is preserved by a raw profile and frozen synthetic
request fingerprints. Both entry points use one engine. Open **Source record**
for a compact snapshot preview alongside raw FHIR. The run trace shows the
actual search response, prepared observation and provider exchange.

For the MIMIC demo:

```sh
.venv/bin/python -m clinical_sim.app --port 8093 \
  --cohort outputs/mimic-fhir-r4/v0.3.1-original-data/cohort.json \
  --fhir-base http://127.0.0.1:8095/fhir --runs runs/mimic-original-data --env-file .env
```

References: [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
and the [official MCP Python SDK](https://py.sdk.modelcontextprotocol.io/).

## Initial model request and limits

The model starts with the question, opaque patient reference, a short presenting
statement from the public complaint document, an API guide and tool schemas.
It receives neither the full chart nor the human viewer's retrieval history.
The app and runner read only the public import bundle, never the private reference
or original source records. Each run uses a fresh tool session.

- At most eight serial retrieval turns and a reserved final call: nine model calls.
- Native read/search/capabilities/pagination tools against the real server.
- `finish_retrieval` is a local control signal, not an HTTP or clinical action.
- Invalid tool requests consume retrieval budget; no automatic model retries.
- 512 output tokens for retrieval calls; 1,024 for the reserved final answer.
  An early direct answer uses the retrieval call's smaller allowance.
- OpenAI Responses: `reasoning.effort=none`, `store=false`, default service tier.
- 180-second wall-time bound; infrastructure failures remain unscored.
- Context accounting starts at 32k and may expand to 64k. The pilot uses a
  conservative UTF-8 byte estimate plus overhead, not a model-specific tokenizer.
  These are harness admission limits, not a provider context-window setting.
  Provider usage is recorded separately. An oversized response is logged but
  withheld in full, followed by finalization with a limitation; no silent truncation.
- No KB, external search, chart mutations, simulated time or clinical scoring.

Patient scope is explicit in searches and enforced by a public-resource allowlist
and returned-resource checks. Includes, reverse includes and arbitrary URLs are not
exposed. Pagination accepts only links returned in the current run. Source fields
are checked for drift against the snapshot. Resource IDs and server versions are
retained in observations; base64 text attachments are decoded without summarization.

## Evidence and tests

Runs save to ignored `runs/workspace/<run-id>/`:

- `trace.jsonl`: initial settings, snapshot fingerprint, model payloads/responses,
  tool results, actual HTTP requests/responses and budget events.
- `result.json`: final answer or explicit failure; no clinical score.

Viewer retrievals are not agent observations. The run log distinguishes a fetched
response withheld for budget reasons from evidence delivered to the model.
Logs and outputs contain clinical data and remain local/ignored.

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/check_workspace.py
```

The second command uses a **local fake Responses endpoint** and the real local
FHIR server. It tests transport encoding, tool-result handoff, finalization and
workspace key/HTTP boundaries. It sends nothing to OpenAI and is not evidence of
Luna compatibility, diagnostic performance or clinical validity. Its outputs go to
`runs/transport-fixtures/` and are labelled accordingly.

Browser checks exercised chart loading, lab navigation, raw resource inspection
and the scripted connection check. Real-provider compatibility and clinical answer
review remain pending until an actual keyed run completes.

The adapter follows the official [OpenAI function-calling guide](https://developers.openai.com/api/docs/guides/function-calling).
The Luna model ID and Responses settings match the read-only inspection of SEAL-ID's
existing transport; SEAL-ID is not imported or modified by this runner.
