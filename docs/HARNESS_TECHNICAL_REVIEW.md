# Harness engineering review

Updated 4 December 2026. See the [engine contract](CONSULTATION_ENGINE.md)
and [pending decisions](DESIGN_DECISIONS_PENDING.md) for implementation and configuration.

- [Large component and control diagram](diagrams/harness-technical.svg)
- [Detailed loop and exit branches](diagrams/harness-loop.svg)
- [State ownership UML source](diagrams/harness-state.mmd)

The SVGs retain readable text when enlarged. PNG previews are beside them.
Amber D1–D8 markers identify review decisions; the default profile is shown. The code references below identify where each behavior is implemented.

## Patterns actually present

| Component | Pattern | What it means here |
| --- | --- | --- |
| Clinician interaction | Human-initiated, single-question consultation | Human selects the chart, sends a question and reviews the answer. Internal retrieval does not pause for human approval. Another question starts fresh. |
| Candidate model | ReAct-style tool-use loop | Evidence → next-action choice → tool result → next choice. This is a structural description, not a claim of reproducing a particular ReAct prompt or exposing private chain of thought. |
| LangGraph | Finite-state controller | `model`, `chart_tool`, `final_answer`; conditional routing and transient state. LangGraph is orchestration, not another reasoning agent. |
| ChatModel | Provider adapter | Translates the internal transcript into Responses API calls and normalizes returned text/function calls. Default Luna, reasoning effort `none`, `store=false`. |
| MCP | Tool protocol adapter and per-question session | Four read-only tools over stdio. MCP does not plan, search independently, add clinical knowledge or grant general filesystem access. |
| FhirAccess | Scoped gateway / reference monitor | Explicit patient scope, fixed-resource allowlist, source-field integrity, allowed query parameters and issued pagination URLs. |
| Human chart viewer | Separate read model | Loads the full allowed chart independently of the model's action budget. Reading a tab does not supply that content to the model. |
| RunLog | Append-only event logging plus final result | Stores model requests/responses, tool observations, settings, hashes and HTTP evidence locally. It is not a resume/checkpoint or automatic replay facility. |
| Voice | Separate input/output adapters | Audio-only transcription gives an editable draft. Local browser speech reads the answer. Neither changes the chart or automatically starts a consultation. |

ConsultationEngine runs the same graph for the browser and CLI. The registry
supports scoped presets and versioned instruction skills. The default enables
neither. Policy and provider are replaceable. Clinical subagents remain deferred.

## What crosses the boundaries

The host pins the entire public chart as an allowlist, but the candidate initially
receives the patient reference, snapshot scope, system instructions, one question,
API guidance and tool schemas. It is not given the chart viewer's contents or a
resource inventory. There is a legacy short-chief-complaint DocumentReference
bootstrap branch; the current source-only collection does not create those notes.

The MCP process receives `mcp-packet.public.json`, containing the public snapshot
and allowed scope metadata. It receives no scoring reference or model API key.
Its tools supply only authorized read/search responses. The model provider sees
instructions, the question, tool definitions and evidence delivered into the
transcript, not that entire packet merely because the host has it.

`FhirAccess` additionally filters snapshot metadata to `temporal_policy`,
`task_policy`, `encounter_reference` and `encounter_period`. Other metadata in
Workspace's manifest whitelist does not currently pass through that filter.

The audit preserves raw FHIR and decoded text attachments. The default transcript uses compact search pages and raw reads. Local source-row
extensions can duplicate the same fact in structured fields. These are alternate
representations, not independent corroboration. Gold answers, private case labels
and retrospective references stay outside the tool packet.

## The loop and its limits

The graph makes one policy call at a time. A response can select a chart tool,
call `finish_retrieval({})`, or return text and finish immediately. Multiple tool
calls in one response are rejected; the provider is also sent
`parallel_tool_calls=false`.

A chart-tool attempt increments the graph action count before parsing or
execution. Recoverable argument/schema/scope errors become a `tool_error` message
and the model may correct its next call. They still consume a slot. The MCP server
has its own counter and deadline; client-rejected calls may never reach that
counter, while the graph still charges them.

Successful observations are retained in full if they fit. A response that exceeds
the maximum context estimate is withheld in full, replaced with a limitation
message, and the graph moves to finalization. At eight attempts, the graph also
moves to finalization. The local `finish_retrieval` control call consumes a model
invocation but no FHIR action.

A normal retrieval call permits 512 output tokens. A direct text answer on that
call ends the run with that smaller allowance. Reserved finalization disables
tools and permits 1,024 tokens. It still checks time and context; reserving a call
does not guarantee that it can complete. The normal maximum is nine model
invocations with eight chart-tool attempts.

The context accounting is `len(serialized_messages_and_tools.encode()) + 1024`,
with additional call/delivery reserves. Capacity jumps from 32,768 to 65,536 when
needed. These are **byte-based estimates named as token estimates in some logs**,
not actual tokenized window sizes. No transcript eviction or
provider-tokenizer accounting occurs. Actual provider usage is logged separately.

The 180-second wall allowance is operational time, not clinical time. It is
checked around operations, with provider requests given the remaining timeout and
tool calls capped at 20 seconds. This is cooperative timeout enforcement, not a
hard real-time process-kill guarantee. No automatic retries run. Clinical time and
patient physiology never advance; recommendations cannot execute orders.

## Decisions marked on the diagram

| Marker | Current behavior | Decision to review | Code |
| --- | --- | --- | --- |
| D1 — initial context | Patient reference, scope and generic API guide; optional counts off by default | Should the bootstrap include a small source-backed resource index, chief complaint or explicit task-specific evidence? Keep any summary separate from original records. | `agent.initial_messages` |
| D2 — retrieval | Standard resource searches; pages of at most ten; no `_sort`; medication search lacks drug-name filtering | What filters, ordering and indexing actually help the question? Whole medication lists currently cost multiple actions and context. | `fhir_access.SEARCH_PARAMS`, `FhirAccess.execute` |
| D3 — context | Conservative byte estimate; compact search or raw JSON; whole-result withholding | First consider accurate token accounting and how to avoid delivering duplicate representations. Decide whether any future evidence projection remains lossless and auditable. | `agent.context_estimate`, `graph_runner.invoke`, `tool_node` |
| D4 — scheduling | One serial call; eight attempts | Retain serial execution or allow explicitly bounded batches? If batching, define charging, ordering, deadlines and error behavior before enabling parallel calls. | `graph_runner.model_node`, `tool_node`, `mcp_server.build_server` |
| D5 — policy/skills | Serial policy with optional instruction skills | Are skills merely instructions, deterministic utilities or model-calling subgraphs? Any future specialist/team must share budgets and keep attribution; it is not present today. | `agent.ModelConfig`, `SYSTEM`, `QUESTIONS`, `ChatModel` |
| D6 — termination | Direct text ends at 512 tokens; explicit finish gets 1,024-token synthesis | Should every successful response go through final synthesis? Should there be a minimum retrieval requirement, or may the policy answer without a tool? | `graph_runner.model_node`, `final_node` |
| D7 — failures | Context/output/MCP-budget errors, infrastructure failures and invalid model responses have distinct outcomes | How much wall time and context should be reserved for finalization? If retries are introduced, which operations are retryable and how are they charged? | `graph_runner.run_graph`, `mcp_client.ChartTools.execute` |
| D8 — session/access | One selected chart and active run per Workspace; local host/origin checks | Multi-user sessions, identity, roles and access grants would be a separate engineering step. Current allowlists and MCP tools do not provide an OS sandbox. | `app.Workspace`, `make_handler`, `FhirAccess` |

See the pending decisions for the recommended order of review.

## Recommended demonstration

**Patient 147** is the clearest first demonstration of the existing loop. It has
ten resources: Patient, Encounter, Condition, Observation, MedicationRequest,
DocumentReference, DiagnosticReport, Practitioner, Organization and Location.
That allows several meaningful kinds of retrieval without a large result backlog.
Its supplied documentation and structured records can be cross-checked. It is a
synthetic source encounter with diagnoses already documented, so demonstrate
chart-grounded synthesis rather than concealment of a diagnosis.

Suggested question:

> Prepare a concise infectious diseases handoff. Cross-check the clinical note
> against the recorded diagnosis, observation and medication order. State the
> prescribed treatment and instructions, distinguish prescriptions from evidence
> of administration, and flag missing information or inconsistencies. Cite the
> FHIR resources you used.

In the EHR, select **Patient 147 → Ask assistant**, paste that question, then open
**Technical details → Retrieval activity**. Watch the searches, returned records,
any follow-up reads, and the final answer's citations. An observed real trace is
the evidence of what the policy chose; the diagram is not a promise of one order.

A manually scripted feasibility check on 4 December retrieved Patient, Encounter,
Condition, Observation, MedicationRequest, DocumentReference and DiagnosticReport
in seven searches, each returning one resource. The actual local FHIR responses
fit below the initial context estimate: approximately 29,449 estimate units with
the static tool schemas. No clinical answer or external model call was made.
Actual model messages, discovered MCP schemas and query choices may change usage.
The seven reads cover the clinical resources; three supporting resources remain
available by reference, and need not all be retrieved for this question.

**Patient 120** is a second, noisier demonstration: 121 resources, including
82 observations and 37 administration events, with triage and a microbiology
result. It is useful for discussing targeted search and stopping decisions.

The initially considered **Patient 115** has 84 resources, including 12 medication
history entries and 21 administration events. A manually scripted broader route
(patient, triage, creatinine, all history and all administrations) crossed the
65,536 delivery estimate at action seven (about 69,011). Under the real graph,
that response would be withheld and the run would finalize; the check continued
outside the graph only to measure the remaining payload. This illustrates a real
context constraint, not a model failure or a completed agent run. No limits were
increased to hide it. The small local reports are `.runtime/harness-demo-fit.json`
and `.runtime/harness-demo-147-fit.json`; they contain counts, not clinical text.

## Implementation references

- `clinical_sim/app.py`: `Workspace.start/access/select_case`, HTTP request handling and worker lifetime.
- `clinical_sim/graph_runner.py`: graph nodes, routing, delivery gate, timeout and failure mapping.
- `clinical_sim/agent.py`: system/task prompts, tools, model adapter, context estimate and event log.
- `clinical_sim/mcp_client.py`: tool discovery, per-question process, local schema checks and error translation.
- `clinical_sim/mcp_server.py`: four tools, per-process attempt counter, deadline and HTTP audit output.
- `clinical_sim/fhir_access.py`: search contract, source checks, pagination and independent human chart retrieval.
- `clinical_sim/speech.py` and `clinical_sim/static/voice.js`: independent transcription and playback.

To regenerate the diagrams, run `node scripts/render_harness_diagrams.cjs` with
installed `@viz-js/viz` and `sharp` available through Node resolution or `NODE_PATH`.
The overview layout is in `scripts/draw_harness_overview.py`; the detailed loop
source is `docs/diagrams/harness-loop.dot`. No network resources or patient data
are embedded in the diagrams.
