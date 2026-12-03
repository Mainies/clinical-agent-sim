# EHR consultation design checklist

The [harness probe work list](HARNESS_PROBE.md) tracks reproduced limitations,
acceptance checks and the recommended development charts. Start with H1–H5.


> Historical planning notes. See the [implemented engine](CONSULTATION_ENGINE.md)
> and [current decision list](DESIGN_DECISIONS_PENDING.md) for status.


Updated 2026-12-03. Checked scope items are decisions; checked implementation items
identify completed work explicitly. Unchecked items require review/work. Defaults
are proposals; [DESIGN.md](DESIGN.md) contains the detailed contract and
[HARNESS_PLAN.md](HARNESS_PLAN.md) records the separation plan and open decisions.

## Settled scope

- [x] One clinician question and one final answer.
- [x] Multiple internal chart-search/retrieval actions are allowed.
- [x] Real FHIR API interaction is part of the task; convert cases to conformant resources and load a FHIR server rather than a custom EHR workflow.
- [x] Fixed chart snapshot; no simulated patient dialogue or clinical-time advancement.
- [x] Clinical summary / handoff, differential diagnosis, treatment/management and infection prevention, subject to case eligibility.
- [x] Candidate KB/reference retrieval and automatic KB injection disabled.
- [x] Lean new output with context capacity allowed to grow as needed.
- [x] Design direction: agent is the policy; harness supplies skills, capabilities and constraints; FHIR is the environment.
- [x] Separate private evaluator skills/references from all policy-accessible capabilities.

## EHR foundation first

The [integrity and display review](EHR_TEST_REPORT.md) records reproduced failures,
fixes, regression evidence and remaining scope. These are engineering checks,
not clinical validation.

- [x] Reject incomplete/duplicate full-chart retrieval and mismatched API responses.
- [x] Reject duplicate snapshot identities and foreign patient references; isolate input state.
- [x] Classify corrupt attachments and missing expected resources as infrastructure failures.
- [x] Display structured medication details, allergy qualifiers, result status and report conclusions.
- [x] Test pagination and injected failures through HTTP, plus synthetic browser edge cases.
- [x] Keep versioned citations from silently opening a different resource version.
- [ ] Agree patient/cohort selection and longitudinal encounter navigation.
- [ ] Agree retrospective versus as-of visibility; implement availability/version rules if required.
- [ ] Clinician review of clinical display fidelity, including microbiology and medication history.
- [ ] Large-chart performance, coverage indicators, result trends and resource-version history.
- [ ] Shared-deployment authentication, server authorization, audit and recovery design.

## Harness separation decisions and work

Decision IDs refer to [the decision register](HARNESS_PLAN.md#decisions-to-resolve).
LangGraph and MCP are implemented. The general policy/skills contracts remain open.

- [ ] H1: Resolve policy/services API and initial execution model.
- [ ] H2: Define typed skill contract, versioning, inputs/outputs, permissions and cost.
- [ ] H3: Mark each skill automatic, policy-invoked or evaluator-only; retain KB-off scope.
- [ ] H4: Freeze compatibility counters, then define shared episode accounting for policy and skill internals.
- [ ] H5: Decide one submission/finalization protocol and reserved allowance.
- [ ] H6: Select context accounting and presentation; evaluate memory skills separately.
- [ ] H7: Decide trusted in-process scope and prerequisites for isolated external policies/skills.
- [ ] H8: Specify retries, hard deadline, cancellation and terminal classifications.
- [ ] H9: Freeze the comparison axis and clinical grading protocol before scored experiments.
- [x] H10: LangGraph orchestration and official MCP SDK; pinned local dependencies.
- [ ] Stage 1: Freeze current serial behaviour using existing and targeted synthetic fixtures.
- [ ] Stage 2: Extract policy and services; preserve requests, delivered observations and terminal outcomes.
- [ ] Stage 3: Add actor/skill provenance, retrieved-versus-delivered tracking and shared accounting.
- [ ] Stage 4: Version and test finalization, token accounting and presentation changes independently.
- [ ] Stage 5: Run reviewed development experiments; report quality, reliability and resource use separately.

## 1 Review methods and interface

- [ ] Compare actual prompts, tool schemas, payloads, pagination, errors and stop rules in the papers/repositories; record versions.
- [x] Model function calling → per-question MCP stdio session → scoped FHIR GETs.
- [ ] Confirm proposed read-only authority: retrieve and inspect; recommendations remain in the answer.
- [x] LangGraph runner with explicit model, chart-tool and final-answer nodes; local audit retained.
- [x] Pilot uses pinned HAPI 9.0.0 and base FHIR R4 validation; no clinical implementation guide is claimed.
- [x] Record validator/terminology configuration, validation outcomes, warning review and source-fidelity checks separately from import acceptance; see LOCAL_FHIR.md.

## 2 Audit sources and build one task

- [x] Identify SEAL-ID's NEJM full-view prompt path in source; it includes `other_data` and uses the family/ranked-differential task.
- [ ] Freeze the full candidate-visible patient projection as the conversion baseline; keep gold/reference fields separate.
- [ ] Review deterministic FHIR mappings for existing sections, preserving unstructured wording and unknown chronology without fabricated encounters or dates.
- [ ] Build one versioned resource bundle and a private source-field mapping ledger; compare retrievable facts with the rendered baseline before database import.
- [ ] Validate/import the bundle and verify resource references and evidence retrieval through actual FHIR API calls.
- [ ] Decide whether a whole-vignette document is accessible or only section documents/resources; record this as an access condition.
- [ ] Inspect a selected case through an explicit loader; do not broadly print records.
- [ ] Identify presentation, chronology, results, reported treatment, author recommendations and infection-prevention content with provenance.
- [ ] Initial NEJM snapshot includes all full-view evidence; any later earlier-cutoff experiment must use supported information-availability timing, not just event/specimen time.
- [ ] Record uncertain chronology and any new assumptions separately.
- [ ] Select eligible question families and avoid answer-revealing wording or identifiers.
- [ ] For summary / handoff, define recipient, purpose and cutoff; build a private inventory of salient facts, pending results and documented plans without hindsight.
- [ ] Write private references distinguishing historical care from acceptable care at the cutoff; record policy/jurisdiction assumptions.
- [ ] Obtain clinical review. Evaluator reference use does not enable candidate KB access.
- [ ] Keep sibling questions, snapshots and variants in one split; NEJM is development evaluation only.

## 3 Review initial context

- [ ] Accept/revise: exact question, labelled clinician context, opaque patient/snapshot IDs, supported encounter/time information, presenting statement and API usage guide.
- [ ] Accept/revise: presenting statement up to 150 words and patient-specific initial packet targeting 1,000 tokens.
- [ ] Verify the statement uses no private labels or future evidence; keep precomputed chart inventory as a separate assisted condition.
- [ ] Keep full-chart dumps and generated summaries off by default; define summary-first separately if needed.
- [ ] Keep summary-as-input experiments distinct from summary / handoff output tasks.
- [ ] Include concise-output, citation and unknown-information rules without case-specific answer coaching.

## 4 Review tools and responses

- [ ] Accept/revise thin `fhir_capabilities`, `fhir_search`, `fhir_read`, `fhir_next_page` wrappers over actual HTTP interactions.
- [ ] Verify supported search parameters and capabilities; preserve invalid-query errors without hidden query repair or custom clinical search.
- [ ] Specify schemas/examples using synthetic fixtures and enforce patient/snapshot scope server-side.
- [ ] Return FHIR JSON, HTTP status and OperationOutcome where supplied; retain raw requests/responses in traces.
- [ ] Accept/revise requested `_count=10`; record server pagination and do not truncate FHIR resources to a token target.
- [ ] Specify DocumentReference/Binary attachment access and deterministic decoding; test that all clinical text is retrievable.
- [ ] Define long-resource/oversized-item behavior without silent truncation or loss of clinical qualifiers.
- [ ] Distinguish empty, absent, pending, unavailable, unsupported and infrastructure-error states.
- [ ] Apply cutoff rules to indexes, counts, date ranges and search metadata as well as resource reads.
- [ ] Expose no KB/browser, SQL/code-execution, write/order or messaging tools initially.

## 5 Review output and context budgets separately

- [ ] Accept/revise 8 serial tool actions, one per turn, plus a reserved final call: up to 9 model invocations.
- [ ] Count discovery, pagination and attachment HTTP reads against the action budget; pilot whether eight calls suffice for native API navigation.
- [ ] Accept/revise new-output allowances of 512 tokens per non-final call and 1,024 tokens for the final call.
- [ ] Accept/revise context capacity starting at 32k and growing to 64k, without changing model or output allowance.
- [ ] Document provider-specific token accounting and hidden reasoning; visible output is not total inference cost.
- [ ] Count instructions, schemas, history and completion reservation when checking request fit.
- [ ] Retain delivered history without automatic compaction or silent eviction; define finalization at the ceiling.
- [ ] Accept/revise the 180-second operational timeout and bounded transport retries; log actual latency.
- [ ] Distinguish usable answers at the action limit, budget exhaustion, incomplete responses and unscored infrastructure failures.
- [ ] Pilot limits on development cases; tune output, context and actions independently, then freeze the comparison profile.

## 6 Review grading and comparisons

- [ ] Confirm concise answer, evidence-linked rationale, uncertainty and requested next steps; recommendations are not executed.
- [ ] Separate structural evidence checks from expert-reviewed clinical rubrics for each question family.
- [ ] Report API correctness, evidence retrieval and clinical answer quality separately.
- [ ] For summary / handoff, grade factual fidelity, important omissions, chronology and recipient usefulness; distinguish documented plans from new suggestions and preserve unknown ownership/contingencies.
- [ ] Accept reasonable alternatives and justified insufficient-information answers; track consequential errors separately.
- [ ] Compare evidence supplied versus retrieved with KB off in both; label expert-selected evidence as extra assistance.
- [ ] Decide whether/how model judges are calibrated against blinded expert review.
- [ ] Report per-family results with case-clustered uncertainty rather than treating sibling questions as independent patients.
- [ ] Specify protected run logs: exact model requests, observations, versions, settings, budgets, errors, outputs and grades.

## First review package

- [x] Implement a local chart viewer, session-only Luna key entry, bounded runner and read-only FHIR tool boundary; see [WORKSPACE.md](WORKSPACE.md).
- [x] Exercise the full runner with a local fake Responses provider and real FHIR; this is an infrastructure test, not a Luna result.
- [ ] Complete the first real Luna run after key entry and review its clinical answer and evidence trace.
- [x] Convert one NEJM case, match its full-view text to SEAL-ID, validate base R4 and import into local HAPI; see [LOCAL_FHIR.md](LOCAL_FHIR.md) for warnings and remaining clinical review.
- [x] Convert all 103 NEJM cases and validate base R4 with exact full-view text matches; full-cohort server import and viewer selection remain outstanding.
- [x] Exercise capabilities, patient-scoped searches, pagination, all resource reads and error responses against the real server.
- [ ] One reviewed snapshot with up to four eligible task/reference pairs; select a summary or handoff variant for the initial package.
- [ ] Synthetic fixture for tool, visibility and pagination examples.
- [ ] Real-server import/search/read/pagination demonstration with a synthetic fixture, then one reviewed converted case.
- [ ] Concrete initial prompt, schemas, representative tool results and final-answer example.
- [ ] Selected pilot budget profile with deviations from defaults recorded.
- [ ] Rubric walkthrough of an acceptable answer, a plausible incorrect answer and an appropriately uncertain answer.

Clinical source review and interface decisions precede substantial implementation.
Human follow-up, multi-agent teams and changing patient state remain later directions.
