# One consultation

One clinician question opens a fresh read-only session on a pinned patient. The policy chooses a read, requests synthesis or answers. The clinician reviews the result. No clinical clock advances and no orders execute.

[Component diagram](diagrams/harness-technical.svg) · [Loop](diagrams/harness-loop.svg) · [Ownership](diagrams/harness-state.mmd) · [Chart contract](FHIR_IMPLEMENTATION.md) · [Next decisions](DESIGN_DECISIONS_PENDING.md)

## Engineering decisions

**02. Keep one serial controller.** Browser and command line use ConsultationEngine. LangGraph owns routing. SerialPolicy implements a ReAct-style choice over observations using one metered provider call per decision. A replacement policy receives copies of the transcript and tool declarations plus a metered completion function. Register trusted Python implementations explicitly in the host. Policy isolation here is an interface convention within a trusted process.

**03. Scope tools at the gateway.** ToolRegistry declares names, versions, schemas, chart.read permission and dependencies. Each MCP session exposes only the enabled operations and presets. Both sides validate arguments. FhirAccess enforces the actual patient and snapshot boundary. A preset can bind arguments to one enabled operation. It cannot grant new access. finish_retrieval stays in the host. No arbitrary module loading, external KB or clinical automation is enabled.

**04. Separate presentation from publication.** The default browser and CLI profile renders searches as cited records with labelled fields, preserving uncommon nested structures. It drops page envelope identifiers, self links and entry fullUrl, keeps pagination, resource metadata, qualifiers and source fields, and decodes plain text once. Exact repeated long source strings may point to their identical value within that record. Direct reads return raw FHIR with decoded attachments. The original gateway response remains in the local log. No LLM creates chart content.

**05. Make budgets and delivery observable.** Defaults allow eight chart attempts, one at a time. Invalid attempts count. Direct answers share the 512-token retrieval allowance. Explicit finish, exhausting attempts or insufficient room for another search routes to a tools-off call with 1,024 output tokens. The 180-second deadline includes transport. Cancellation cannot guarantee immediate termination of blocking provider I/O.

The default estimate is UTF-8 bytes of the internal serialized transcript and tools plus 1,024 overhead and an output allowance. Capacity grows once from 32,768 to 65,536 estimate units. Provider usage is logged separately. The compact profile checks whether the full observation fits with the final prompt. Otherwise it substitutes a limitation notice. If even finalization cannot fit, the run ends unscored. No silent clipping or transcript eviction occurs.

## Run locally

Use the repository virtual environment with requirements.lock.txt installed and the registered HAPI server running on port 8088. Run commands from the repository root.

```sh
.venv/bin/python -m clinical_sim.app --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json --profile config/compact.json
.venv/bin/python -m clinical_sim.consult --bundle outputs/ehr-fhir-r4/v0.1-source-only/chart-001/bundle.json --profile config/compact.json --question "Summarise the documented presentation and cite the chart."
```

The browser accepts the OpenAI key in memory or via the existing local --env-file option. The CLI reads environment variables. A blank profile model inherits CLINICAL_MODEL_ID or the Luna default. Credentials stay outside profiles. The CLI prints the result directory only. Use approved endpoints for any data sent to a provider.

Use config/raw_fhir.json to reproduce the previous default prompt, tool schemas, raw observations and legacy context threshold. The compatibility run_agent entry point selects that behaviour. The golden synthetic test pins the original transcript and MCP request digests. For a rendering-only experiment copy compact.json and change only renderer. The two shipped profiles also differ in context_strategy.

## Extend without changing the loop

Add the following fields to a copy of a profile to try a synthetic example. The skill is trusted instruction text. It cannot run code, allocate calls or change permissions. It appears in the system prompt for the whole consultation. The host rejects disabled dependencies before starting.

```json
{
  "chart_index": true,
  "presets": [
    {"name":"example_observations","version":"1","description":"Search Observation with patient-scoped params","operation":"fhir_search","fixed":{"resource_type":"Observation"}}
  ],
  "skills": [
    {"name":"example_review","version":"1","instruction":"Quote the recorded value and unit. Cite the resource. State when a unit is missing.","requires":["example_observations"]}
  ]
}
```

Use a fresh engine with an injected policy and matching profile policy name for a different decision rule. Inject a provider factory for a different model connection, a session factory for a different executor, or a BudgetController factory for a labelled estimator. A new primitive requires a scoped gateway implementation, declared schemas, MCP argument support and isolation tests. A preset cannot implement a multi-read workflow.

## Inspect and verify

See the [version 2 event contract](HARNESS_EVENTS.md) for field meanings,
failure handling and the offline trace checker. Clinical time remains in the
source evidence. Execution time is recorded separately.

Local traces contain sensitive chart content. Restrict access and do not commit them. Compare tool_result (retrieved), observation (prepared or withheld), model_request (actual outgoing payload) and model_response (returned usage and corresponding tool call IDs). A prepared observation alone does not establish delivery. Provider receipt cannot establish that the model used the evidence. The started event pins configuration, runtime versions and snapshot hash. result.json records termination and leaves clinical_score null.

```sh
.venv/bin/python -m unittest discover -s tests
node --test tests/test_chart_display.cjs tests/test_voice.cjs
.venv/bin/python -m clinical_sim.consult_smoke --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json chart-001 chart-104 chart-147
```

The last command uses scripted choices, local MCP and real HAPI searches. On 4 December the three pages contained 3, 3 and 1 observations respectively. Raw versus compact UTF-8 sizes were 4,587 to 3,343 bytes, 6,026 to 5,040 and 1,396 to 901. Pagination URLs and metadata can vary. This checks transport and representation only. Clinical fidelity across all charts and effects on reasoning remain unmeasured.
