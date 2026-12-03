# EHR consultation evaluation design

See the [MIMIC temporal audit](MIMIC_TEMPORAL_AUDIT.md) and the
[consultation event contract](HARNESS_EVENTS.md) for the current evidence and execution boundaries.


Updated 2026-12-04. The [consultation engine](CONSULTATION_ENGINE.md) implements
the serial policy, profile, registry and rendering boundaries. The [FHIR guide](FHIR_IMPLEMENTATION.md)
covers the shared chart. Use [pending decisions](DESIGN_DECISIONS_PENDING.md) for the
next discussion. These documents supersede earlier proposed runtime details below.
Clinical grading
remains unimplemented. Settled scope reflects the discussion. Interface details and numerical
limits are proposed pilot defaults, not validated best practices or final settings.
Review them in [CHECKLIST.md](CHECKLIST.md).

A separate [Synthea compatibility pilot](LOCAL_FHIR.md#synthea-encounter-compatibility-pilot)
now exercises the same viewer/gateway with a ten-resource encounter slice. This
is retrospective export-time state with documented diagnoses visible, suitable
for interface and summary testing rather than blinded diagnosis. No as-of
reconstruction or scored model evaluation is claimed. The shared tool schema now
supports structured encounters, conditions and medication resources; broader
resource types are advertised with type-specific search parameters. This is an
interface extension, not the proposed policy/harness architectural refactor.

## One EMR

All 147 prepared charts now share one viewer on 8090 and one FHIR endpoint on
8088. The registered cohort is `outputs/ehr-fhir-r4/v0.1-source-only/cohort.json`.
No source-based classification appears in the patient list or chart navigation.
Clinical findings are selected by standard FHIR Observation categories; labs and
vitals use Results, medications use Medications, and original documents use
Documentation. No dataset-specific display tabs remain.

Consolidation copies the validated bundle bytes exactly and records provenance
in a private registration ledger. Neutral display labels do not create clinical
names or MRNs. Existing patient/encounter boundaries, private references and
membership stay intact. In particular, 43 MIMIC admission snapshots still represent
26 original patients; they are not merged into invented longitudinal charts.
All 147 chart reads and cross-chart rejections passed against the common server.
Earlier standalone ports below describe the prior setup.

## Settled initial scope

For the separate [MIMIC proof of concept](MIMIC_POC.md), use the public demo only,
first-listed infection admissions, and admission +24h as the evidence boundary.
The screen selects 43 admissions from 26 patients. Keep retrospective diagnostic
labels and later investigations in private review artifacts. Review later tests
when visible evidence is insufficient; do not reveal future results, advance time,
or fabricate reports. Clinical eligibility and rubric drafts are not yet adjudicated.

All 43 MIMIC admission snapshots are now served as base-R4 charts in the separate
local EHR on 8093 (FHIR API on 8095). Admission-isolated surrogate Patient identities
prevent searches crossing encounters; private source-patient linkage preserves
split grouping. Relative-time extensions retain the frozen packet's timing without
inventing calendar dates. One selected chart is pinned per question/run. The viewer
supports cohort selection and question/trace capture; grading remains off. See
[MIMIC implementation and checks](MIMIC_POC.md#live-mimic-ehr-demo).


One clinician question, multiple internal agent-tool interactions, one final
answer. The agent may search and inspect a fixed patient chart. There is no
follow-up human conversation, simulated patient interview or advancing clinical
clock during the consultation. Recommendations do not execute orders.

Real FHIR API interaction is part of the evaluation. Convert source evidence into
FHIR-conformant resources and load a FHIR server; do not construct a bespoke EHR
workflow or invent encounters to make the patients fit one. Conformance is a build
requirement. All 103 NEJM cases have passed base-R4 instance validation with reviewed
structural warnings, with exact supplied clinical field values preserved. The active collection is
`v0.3-original-data`; all 103 cases pass API round-trip and cross-chart access checks.
Clinical adjudication remains outstanding.

Question families are clinical summary / handoff, differential diagnosis,
treatment and management, and infection prevention. Summary and handoff are
prompt variants within one family. Each case supports only questions with
sufficient evidence and a defensible reference.

Differential diagnosis is the core task across the NEJM collection. Use the full
SEAL-ID candidate-visible evidence as the starting snapshot; do not impose an
earlier presentation-only cutoff that removes supplied investigations. Other task
families depend on the available content and reference support.

KB access is disabled: no reference-search tool, internet access or automatic KB
injection. The model retains pretrained knowledge; this is not an evidence-only
reasoning claim. Historical copied inputs and manifests stay intact, but their
presence does not enable a runtime capability.

Keep new generated output lean while allowing context capacity to grow as needed.
Generated tokens, retrieved evidence, context capacity and clinical time are
separate quantities.

## Research unit and architecture

### Clinical chart presentation

The current charts contain only supplied source evidence. NEJM case JSON fields
are mapped to Patient source demographics, laboratory Observations and case-data
Observation panels. Do not generate DocumentReference, Composition or
DiagnosticReport resources from those fields. No defaults for age units, invented
dates, statuses, notes or reports. This guarantees fidelity to the supplied JSON,
not to an unaudited upstream extraction of the published article. Answer-bearing
construction fields and AI reviews remain private. Original Synthea notes and
reports stay because they exist in the source export; their clinical content and
attachments are unchanged. Source-only checks reject added or changed evidence.

Patient details and admission details are separate clinical views. Overview lists
original documentation only and a compact demographics panel. The current MIMIC
cohort has no original narrative notes, so its documentation list is empty.

The v0.3.1-original-data conversion removes all generated DocumentReference
resources, including ED reports, demographics prose, chief-complaint extracts and
conversion-provenance documents. Original demographics live on Patient with an
explicit public source-row extension. ED triage/vitals rows are Observation panels;
home medication rows are MedicationStatement. Source values, nulls, units as
available, and admission-relative timing are preserved. No authored patient
narrative, temperature conversion or inferred medication administration is added.
Timing and unit limitations remain explicit metadata, separate from clinical data.

The viewer separates ED table data from laboratory/ICU results, medication history
from administration events, and source details from clinical documentation.
Approximate ages remain qualified; top-coded ages are masked. Birth dates and
medical record numbers are never derived from ages or synthetic chart IDs.
The same corrected resources are supplied to the candidate through scoped MCP
FHIR tools. Prior bundles/runs are archived, not rewritten; original datasets remain
unchanged. This is not an OpenEMR migration or a claim of clinical validation.

### Consultation architecture

The unit is a question plus a patient chart snapshot at a defined clinical touch
point. Sibling questions, snapshots and variants stay in one split and count as
correlated observations.

```mermaid
flowchart LR
    Q[Clinician question] --> H
    P[Frozen task and run policy] --> H
    subgraph Harness[Evaluation harness]
        H[Episode supervisor]
        B[Shared budget and event ledger]
        K[Versioned skill registry and execution]
        M[Metered model gateway]
        T[Scoped FHIR gateway]
        H --- B
        H --- K
        K --- B
        B --- M
        B --- T
    end
    H -->|Task packet and skill results| A[Agent policy]
    A -->|Model requests| M
    M <-->|Provider API| L[Selected model]
    A <-->|Tool requests and delivered observations| T
    T <-->|Read-only FHIR API| F[FHIR environment]
    A -->|Invoke skill or submit answer| H
    H -->|Answer and trace| E[Independent evaluator]
    R[Private reference and rubric] --> E
```

This diagram shows the **target boundary**, not today's class structure. See the
[refactor plan](HARNESS_PLAN.md), [boundary diagram](diagrams/harness-boundaries.mmd),
and [proposed execution sequence](diagrams/harness-execution.mmd).
The [current control flow](diagrams/agent-control-flow.mmd) and
[current state ownership](diagrams/agent-state-ownership.mmd) remain implementation references.

Keep construction state, published chart, delivered observations and actual model
context distinct. Private diagnoses, future events, source discussion and grading
references never enter candidate-accessible data. The service enforces patient,
encounter and cutoff boundaries for every tool, including search indexes and metadata.

A model turn is one invocation; a tool action is one operation; a consultation
ends with one answer. Reading a resource establishes access, not understanding.
Model turns update observations, not the patient's clinical course.

## Harness and candidate boundaries

The **agent is the policy**: it selects the next operation, its arguments and when
to submit, based on the task, available observations and its internal state. The
**harness supplies capabilities and constraints**, including versioned skills for
individual stages of the workflow. It defines the experiment and enforces its rules.
Skills may provide instructions, deterministic routines or bounded model-assisted
operations; they are not necessarily separate agents. All model usage within an
episode, including skill internals, is metered. Multi-agent policies remain deferred,
but the interface must not require every policy to follow our current serial loop.

| Owner | Responsibilities | Boundary |
| --- | --- | --- |
| FHIR environment | Persist validated public resources; execute declared API interactions | FHIR conformance does not define clinical fidelity, authorization, or model-visible presentation. Setup/import is separate from candidate access. |
| Agent policy | Select next action/skill and arguments, use returned evidence, propose submission; model/planner/team implements the policy | Receives only the public task packet, declared skill descriptions and restricted services. No private references, raw environment handle or provider credentials. |
| Harness | Task packet, skill registry and execution, tool contract, admission checks, shared accounting, observation delivery, lifecycle, traces and terminal status | Enforces constraints in code independently of the policy prompt. Automatic assistance is explicit and versioned; no hidden query repair or gold-selected evidence. |
| Evaluator | Reference access, citation/evidence checks, clinical rubric and aggregate metrics | Runs separately; feedback is not returned to the candidate during the episode. Infrastructure failures stay unscored. |

Proposed logical interface: `AgentPolicy.run(task_packet, services)` returns a
submission. The services expose `model.generate`, `tools.call`, `skills.invoke`
and `budget.status`. A harness skill need not make a model call; a model-backed
skill must use the same metered model gateway as the policy.
The harness validates and accepts at most one final submission; it may close the
episode before submission on cancellation or a hard limit. An explicit finalization
phase must revoke retrieval authority; a prompt saying "stop retrieving" is insufficient.
Exact Python types and sync/async execution are open decisions in the plan.

The model gateway records actor identity, call purpose, actual model request,
provider response and usage. It checks request fit and reserves available allowance
before dispatch. The tool gateway checks patient/snapshot scope, charges attempts,
executes permitted FHIR requests, and records what was actually delivered. Atomic
reservations are required before concurrent execution is enabled. Budgets apply to
the entire episode, not separately to each actor; critic and summarizer calls count.

The policy may not access the full public snapshot allowlist: it contains chart
content the candidate must retrieve. That allowlist stays inside the trusted tool
boundary. Provider secrets, import access and private grading data also remain
outside candidate services. The current in-process Python application is a trusted
implementation boundary, **not an isolation boundary for arbitrary candidate code**.
Supporting third-party policies/skills requires process isolation, restricted network
and filesystem access, mediated model calls, and cancellation of outstanding work.

### State and context ownership

Keep these stores distinct:

1. **Environment state:** immutable public chart snapshot and server versions.
2. **Retrieved data:** HTTP responses, including results later withheld from the model.
3. **Delivered observations:** observation ID, resource versions, actor recipient,
   presentation version and whether delivery succeeded.
4. **Policy context:** exact requests to each model, including summaries, skill outputs or delegation.
5. **Execution state:** attempts, model calls, usage, reservations, deadlines and terminal reason.
6. **Private evaluation state:** source references, rubrics and grades.

Retrieval, delivery, inclusion in model context and citation are different events.
The current `FhirAccess.seen` tracks validated retrieval, not all four. Replaying
recorded tool interactions should reproduce observations; repeating model calls
is a new trial and need not reproduce the answer.

The harness owns the initial public packet, tool-result presentation and supplied
memory/context skills. The policy chooses how to use optional skills and maintains
its reasoning state. Any automatic compaction or summary trigger is a harness
profile choice and must be declared. For the first baseline keep the complete
delivered transcript and no summarization. A model-backed summary skill consumes
episode budget even when the harness triggers it automatically.

### Skills within the harness

The skill registry is proposed; no skill plugin mechanism is implemented today.
Existing helpers can be wrapped as skills without changing their behaviour.

| Stage | Possible harness skill | Proposed initial treatment |
| --- | --- | --- |
| Task/context preparation | Build public packet; provide FHIR usage instructions | Automatic deterministic setup; existing brief and API guide only. |
| Retrieval | FHIR query guidance; scoped search/read/pagination operations | Existing API tools remain exposed; optional procedural guidance must be versioned. No hidden extra retrieval or query repair. |
| Evidence handling | Decode attachments; normalize presentation; track source IDs | Existing deterministic decoding automatic. Compaction, deduplication and summarization are separate proposed variants. |
| Finalization | Answer-format instructions; report cited resource IDs | Define one submission contract. Any model-assisted checking or revision is metered and separately declared. |
| Evaluation | Resolve citations; assess factual support and clinical rubrics | Private evaluator skills, unavailable during policy execution. Clinical grading remains unimplemented. |

Every skill declares an ID/version, purpose, inputs/outputs, allowed data scope,
underlying tools/model calls, budget charges, and failure behaviour. Declare its
activation as **automatic**, **policy-invoked**, or **evaluator-only**. Instruction-only
skills add prompt content; they do not grant authority. Executable skills cannot
bypass gateways, acquire broader access or reset budgets. Log parent skill calls
and underlying operations without charging the same model/HTTP operation twice.

Skills are procedural assistance, not a back door to the disabled KB. Introducing
clinical guidelines or external reference retrieval changes the knowledge-access
condition and needs its own decision. Skills cannot inspect hidden diagnoses to
select evidence. Automatic transformations preserve raw artifacts and record the
actual observations and text delivered to the policy.

An evaluation result belongs to **policy version + harness/skill profile + environment
snapshot + budget profile + grading version**. For model/policy comparisons freeze
the harness skills. To study a skill, hold the policy fixed and change that skill
as a declared experimental factor. Avoid attributing harness assistance to the model.

### Current implementation and proposed separation

`clinical_sim/agent.py::run_agent` delegates to `graph_runner.py`. LangGraph owns
the model/tool/final-answer transitions and explicit consultation state.
`mcp_client.py` opens a fresh stdio session to `mcp_server.py` for each question;
the server uses `FhirAccess` for snapshot checks and HAPI HTTP calls. `ChatModel`
retains the provider adapter, `RunLog` persists events, and `Workspace` launches
the worker. The legacy serial runner remains for synthetic parity tests.
The generic policy/skill contracts below are still proposals.

The pilot's eight serial iterations and reserved final model call describe the
**baseline policy and harness profile**, not a universal definition of an agent. A
later team can allocate its shared computation differently. Environment requests, model
invocations, generated tokens and wall time remain separately counted quantities.
The unresolved policy choices and their sequencing are recorded in
[HARNESS_PLAN.md](HARNESS_PLAN.md#decisions-to-resolve).

## Proposed initial context

Supply the following packet before the first model call:

1. Role, read-only scope, citation format, missing-information behavior and final
   response instructions.
2. Exact clinician question and explicit clinician-supplied context, labelled
   separately from chart facts.
3. Opaque patient/snapshot IDs and encounter IDs only where supported. Include
   the evidence boundary and known time information; do not invent a clinical
   timestamp. IDs must not encode diagnoses or source answers.
4. A source-backed presenting statement targeting at most 150 words. Include
   presentation and basic demographics where supported and relevant; do not use
   private diagnoses to select clues or include hindsight commentary.
5. A small, versioned API usage guide describing available interactions and
   patient-scope rules. Proposed: no precomputed chart inventory in the primary
   API-interaction condition; the agent discovers resources through FHIR searches.
   An inventory-assisted condition can be evaluated separately.
6. Fixed tool definitions and remaining computational budget.

Target 1,000 tokens for patient-specific initial content, excluding instructions
and tool schemas. Keep the API guide concise and retrieve case details through
the API. Version the packet and share it across candidate models.

Do not preload the full chart or an LLM-generated clinical summary by default.
Summary-first can be a separate ablation with provenance and fidelity review.
This input-context choice is separate from asking the agent to produce a clinical
summary or handoff as its evaluated output.

## Proposed tools and data interface

The primary condition uses a real FHIR REST API. Proposed baseline: FHIR R4
(4.0.1), with a pinned server release and declared supported resource/profile set.
The local pilot uses HAPI FHIR 9.0.0 with persistent H2 storage. Local resource bundles
are conversion/import artifacts, not a substitute for server interaction.

The harness supplies thin model-callable wrappers. MCP now carries these tools;
it does not replace FHIR or supply clinical permissions, context or evaluation.
Proposed tools map directly to server interactions:

| Tool | Contract |
| --- | --- |
| `fhir_capabilities` | GET `/metadata`; return the server CapabilityStatement. |
| `fhir_search` | GET `/{resourceType}` with explicit FHIR search parameters; return the search Bundle and pagination links. |
| `fhir_read` | GET `/{resourceType}/{id}`; return the FHIR resource. Version-specific reads only if declared supported. |
| `fhir_next_page` | Follow a server-issued next-page link within the authorized base and case scope. |

The model sees native function schemas discovered from our MCP server. A
`finish_retrieval` control signal proceeds to the reserved final call without a
FHIR or MCP request. The human chart viewer uses separate
retrieval sessions; viewing the chart does not preload the model's context.

These are proposed wrappers around the standard
[FHIR REST interactions](https://hl7.org/fhir/R4/http.html). Freeze supported search
parameters against the server's
[CapabilityStatement](https://hl7.org/fhir/R4/capabilitystatement.html) and integration
checks. Do not silently translate natural-language searches into FHIR queries,
repair invalid parameters or synthesize results outside the server. Custom chart
search and computed observation-trend tools are deferred assisted conditions.

Use an isolated case snapshot or equivalent enforced authorization scope. Validate
all requests, references, includes and pagination against that scope. Patient
filters alone are not an authorization boundary. Private labels/references never
enter the candidate-accessible server. Candidate credentials are read-only;
conversion/import uses a separate setup path.

Return FHIR JSON, HTTP status and OperationOutcome when provided. Keep the raw
request/response in the trace. Start with requested `_count=10` for searches;
record actual server paging behavior. A resource-count limit is not a token limit.
Do not truncate resources to the former 1,500-token target. Check context fit and
retain explicit pagination; oversized responses produce a logged budget condition,
not a fabricated empty result. Define and test long-document retrieval before
selecting the final context ceiling.

DocumentReference attachment access must also be specified: support inline text
with deterministic decoding, or authorized Binary/local attachment reads, without
LLM summarization. Preserve the original payload and decoded content in the trace.
Do not fetch arbitrary external attachment URLs. Decode-only presentation is not
an additional clinical action; a further HTTP retrieval consumes another action.

Count each candidate-requested HTTP retrieval, including capability discovery and
pagination, against the tool budget. No hidden multi-request aggregation. Revisit
the provisional eight-action limit in the API pilot because navigation now consumes
that budget. Record API correctness, evidence retrieval and clinical answer quality
separately; a valid API call alone is not clinical success.

Distinguish empty search Bundles, missing resources, pending findings, unsupported
queries and infrastructure failures. Missing data never becomes a negative finding.
The initial profile exposes no write/order/message, simulated patient, KB, browser,
SQL, shell or arbitrary code-execution tools.

Candidate resources: Patient, Observation, DiagnosticReport, DocumentReference,
and MedicationStatement; add Encounter, Condition, AllergyIntolerance,
MedicationRequest or MedicationAdministration only where source evidence and
resource semantics support them. Do not create every resource type for every case.

Validation covers structures, required fields, bindings, invariants and any declared
profiles, plus reference resolution and source fidelity. Record validator/version,
terminology configuration, errors and reviewed warnings. Import acceptance alone
is insufficient evidence of conformance; automated checks also cannot establish
clinical fidelity. See [HL7 validation guidance](https://hl7.org/fhir/R4/validation.html).

## Proposed turns and token policy

Freeze a profile before comparing models. Do not silently increase one candidate's
budget after observing failures. These starting values describe the existing serial
baseline and require pilot review; they are not universal caps for every future
candidate architecture. The separation refactor preserves them before any policy change.

| Quantity | Proposed default | Reason |
| --- | --- | --- |
| Human exchanges | One question and one answer | Settled scope. |
| Tool actions | At most 8, one serial call per model turn | Bounded, inspectable retrieval. |
| Model invocations | At most 9: up to 8 tool-selection calls plus a reserved final call | May finish early; tools exhausting does not prevent an answer. |
| New output per non-final call | 512 tokens | Prefer tool selection over narrated deliberation. |
| New output for final call | 1,024 tokens | Concise answer, rationale, citations and limitations. |
| Context capacity | Start at 32k; grow to 64k as needed | Retain evidence without forcing short memory. |
| Consultation wall time | 180 seconds | Operational bound, unrelated to clinical time; review against provider latency. |

The context values include instructions, schemas, history and reserved completion
capacity. Grow when the next request would not fit, keeping model identity and
output allowance unchanged. Select a model supporting the upper capacity or
report a different explicit profile. Record input size and growth events. A larger
window permits more evidence; it does not require filling the window.

The current pilot uses conservative byte-based context estimates plus overhead;
it does not yet use a provider-specific tokenizer. Actual provider token usage is
logged. The selected Luna Responses profile uses reasoning effort `none` and
disables response storage. Numerical limits remain provisional for the first run.

Output limits refer to response allowances. Providers differ in whether completion
limits also consume hidden reasoning tokens. Before execution, document the adapter
mapping, configure reasoning separately where supported and record provider usage.
Do not claim a 512-token response allowance equally bounds inference cost across
providers. If a tool-selection call ends the task early, it uses that call's smaller
allowance; the reserved final call is the route to the full final-answer allowance.

Retain the delivered transcript initially, without compaction, cross-case memory
or silent history eviction. Reserve space for finalization. If further retrieval
would exceed 64k, stop tools and finalize from the existing fitting context with
an explicit limitation. If even the final request cannot fit, record context-budget
exhaustion. Enforce response pagination and request-fit checks before model calls.

At the tool limit, disable tools for the reserved final call and record
`tool_budget_exhausted`, even if a usable answer results. Invalid model requests
consume an action slot. The current runner has no automatic retries. If bounded
transport retries are introduced, they must be logged and must not grant a fresh
reasoning attempt. Timeouts/provider failures without complete answers
remain unscored infrastructure failures; explicit computational-cap failures are
reported separately. Neither is silently counted as a clinical outcome or removed
from run accounting.

If needed, compare 4, 8 and 16 tool-action profiles on development cases, updating
invocation counts accordingly. Tune output length independently of context capacity.
Repeated truncation warrants profile review, not hidden per-case extensions.

## Sources and question construction

### NEJM conversion baseline

Read-only inspection of SEAL-ID on 2026-12-02 identified the NEJM path:
`workflows/prediction.py::load_nejm_cases` ->
`evaluation.py::adapt_evaluation_case` ->
`workflows/base_prediction.py::_prediction_request` ->
`prompts/base_evaluation.py` and `prompts/rendering.py::render_patient`.
These paths are relative to SEAL-ID's `src/seal_id/`, not runtime dependencies
of this repository. All 103 converted full-view baselines subsequently matched
the adapter/renderer exactly; this establishes text fidelity, not clinical review
or model performance.

The full NEJM view renders chief complaint, demographics, history, examination,
laboratory results, imaging and other clinical data. The separate masked view
omits `other_data`; use the full view for our initial conversion. The task asks
for disease family and one to five ranked differential diagnoses. This is distinct
from SEAL-ID's newer synthetic `case_text` assessment task.

Build the EHR from the candidate-visible patient projection, not the complete
source object. Keep `final_diagnosis`, accepted terms and source provenance private.
Retain supplemental diagnostic evidence already visible in the full view, even
when highly informative; do not remove it by matching the hidden answer. The
rendered patient text is our information-preservation baseline, not necessarily
the original publication's verbatim vignette.

FHIR R4 mapping used for the first pilot, pending clinical review:

| Visible input | Proposed representation |
| --- | --- |
| Chief complaint, history, narrative examination | Clinical note documents indexed by DocumentReference; preserve wording and section boundaries. |
| Demographics | Patient fields where semantics match; retain age and contextual details in the note rather than inventing a birth date or treating reported sex as automatically equivalent to administrative gender. |
| Labs and clearly structured measurements | Observation, preserving numeric or textual values, units, reference ranges and qualifiers; keep text when coding or numeric parsing is uncertain. |
| Imaging and supplemental investigation reports | DiagnosticReport with linked Observations where appropriate; preserve unclassified supplemental text in a document. |
| Reported medications within history | Initially preserve in notes; optional reviewed MedicationStatement extraction. Do not manufacture orders or administration events. |

The resource choices follow HL7's descriptions of
[DocumentReference](https://hl7.org/fhir/R4/documentreference.html),
[Observation](https://hl7.org/fhir/R4/observation.html),
[DiagnosticReport](https://hl7.org/fhir/R4/diagnosticreport.html) and
[MedicationStatement](https://hl7.org/fhir/R4/medicationstatement.html).

Start with deterministic mapping of existing structured fields and verbatim note
sections. Model-assisted extraction is optional later and requires review; no
generative rewriting is needed to create the first chart. Record source-field
pointers for every mapped fact in a private conversion ledger. Any candidate-facing
provenance uses safe resource IDs, not source paths or diagnosis-bearing IDs.

The first snapshot contains all full-view evidence. Preserve supplied relative
chronology; do not infer calendar timestamps, result availability times or hospital
encounters. A synthetic snapshot anchor, if required, is packaging metadata and
must be labelled as such. Required resource fields need explicit mapping rules;
FHIR validation alone does not establish clinical fidelity.

Create and validate a versioned resource bundle, then import it into the selected
FHIR server and verify retrieval through its API.
Review that every baseline fact remains retrievable, no facts have been added,
references resolve and private fields remain inaccessible. Preserve the complete
rendered baseline privately for comparison. Whether the chart also offers that
entire text as one document is a separate access condition: it would let the agent
bypass section-level retrieval. Source inputs and manifests remain unchanged.

### Additional task references

Audit NEJM content through explicit loaders before selecting a case. Treatment
and management may already be reported; their availability in our copied inputs
has not yet been assessed. Separate reported care, author recommendations and new
assumptions. Preserve original bytes/manifests; derived snapshots belong in separate
versioned private outputs.

| Family | Reference requirements |
| --- | --- |
| Clinical summary / handoff | A reviewed inventory of salient visible facts, chronology, active problems, documented treatment, pending results and uncertainties at the cutoff. Handoff additionally covers documented outstanding tasks, ownership and contingency plans where available. Grade factual fidelity, clinically important omissions, temporal accuracy and usefulness to the stated recipient; do not require matching a single reference wording. |
| Differential diagnosis | Reasonable alternatives, supporting/conflicting findings, discriminating information and what is knowable at the cutoff. The eventual diagnosis is not automatically the only acceptable answer. |
| Treatment and management | Reported care/rationale where present, prerequisites, acceptable alternatives, consequential errors and uncertainty. Historical care is not automatically optimal. |
| Infection prevention | Supported exposure/transmission context, setting and applicable dated guidance or local policy. Skip questions whose necessary facts are missing. |

Independent reviewers may consult documented references for private rubrics; that
is separate from candidate KB access, which remains off. Do not claim candidate
guideline-grounded retrieval. State policy/jurisdiction assumptions when they affect
acceptable answers. Missing chronology and future findings remain unknown unless
explicitly authored and labelled.

NEJM is development evaluation, not training data. Synthetic fixtures can test the
interface but do not establish clinical validity. Keep all siblings in one split.

## Output and evaluation

For summary / handoff tasks, specify the recipient, purpose and cutoff in the
prompt. Proposed summary structure: brief patient overview, relevant course,
active problems, current documented treatment and unresolved information. A
handoff adds pending results, outstanding actions and documented contingencies.
Missing ownership or plans remain unknown; any requested new recommendations
must be labelled separately from documented plans. Neither variant sends a
message or transfers responsibility in the environment. Use the same proposed
retrieval and token budgets initially, reviewing adequacy by task family.

Proposed response: direct answer; concise rationale with supporting/conflicting
chart evidence; uncertainty/missing information; next steps where requested; and
computational limitations when applicable. Cite resource IDs/versions, not private
source labels. List missing information without opening another human turn.

Grade evidence fidelity separately from clinical appropriateness. Structural checks
cover citations, visibility and values; independently reviewed clinical rubrics
cover the four question families. Accept defensible alternatives and track
consequential errors separately from completeness.

Start with evidence-supplied versus evidence-retrieved conditions, using the same
available facts and no KB. Expert-selected evidence is an assisted baseline, not
an identical information-access condition. Summary-first/index-first and budget
ablations follow when useful. Report per-family results, uncertainty, usage and
failures, accounting for clustering by source patient/case.

Log exact candidate requests, tool schemas/calls/results/errors, delivered versions,
model settings, context/output budgets, latency, usage, final answer and grader
version. Protect these private artifacts. Action replay should reproduce observations;
fresh model runs remain stochastic trials.

## First deliverable and deferred work

Next engineering work follows [HARNESS_PLAN.md](HARNESS_PLAN.md): agree the contracts,
extract the existing serial candidate without changing behaviour, then add explicit
accounting and evaluate separately versioned policies. Conversion of 103 cases and
one-case API/viewer operation are complete; cohort import/selection is a separate
workstream. Prepare one clinically reviewed snapshot with eligible task/reference
pairs before claiming evaluation readiness or scaling scored experiments.

Multi-agent teams, follow-up human dialogue, simulated interviews, orders,
messaging, advancing clinical time, treatment-dependent physiology and clinical
outcome claims are deferred. The earlier long-horizon hospital design is a possible
later direction, not a requirement for this version.
