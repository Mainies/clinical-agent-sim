# Harness and agent policy separation plan

> Historical planning notes. See the [implemented engine](CONSULTATION_ENGINE.md)
> and [current decision list](DESIGN_DECISIONS_PENDING.md) for status.


Updated 2026-12-03. LangGraph orchestration and per-question MCP stdio tool
sessions are implemented. The broader policy/skills contracts remain design work.
The agent is the policy. The harness supplies the permitted capabilities, skills,
observations and execution constraints. FHIR is the external data environment.
The evaluator has separate private references and does not coach the policy.

## What is agreed and what is proposed

Agreed direction: separate these boundaries; allow harness skills at each stage;
preserve fixed-snapshot, read-only, single-question scope and disabled KB access.
The serial Luna implementation is the first policy, not the definition of all
policies. Teams, new skills and new budgets are later experimental conditions.

Current `run_agent()` delegates to a LangGraph state graph. Chart dispatch crosses
MCP to a separate process, where `FhirAccess` retains the patient/snapshot boundary.
Synthetic parity checks preserve delivered clinical messages, action counts and
finalization; MCP discovery changes tool-schema serialization. The proposed skill
registry and general policy/services contract are not implemented.
The existing eight-turn setting is a pilot default, not a literature-established optimum.

## Decisions to resolve

Recommendations below are proposed defaults, not approvals or implemented features.

| ID | Decision | Recommended starting point | Resolve before |
| --- | --- | --- | --- |
| H1 | Policy/service interface and execution style | One policy entry point with task packet and restricted model/tool/skill/budget services; first adapter remains serial. Keep logical services framework-neutral. | Extraction |
| H2 | What constitutes a harness skill? | Typed instructions or callable routines with version, scope, activation, result schema, cost and errors. Wrap existing helpers first; do not add assistance during extraction. | Extraction |
| H3 | Who triggers each skill? | Public packet/decoding automatic; retrieval chosen by policy; grading evaluator-only. Explicitly decide later summary/checker triggers. | Skill implementation |
| H4 | Budget units and scope | Preserve current iteration/action/call semantics for compatibility. Subsequently use one episode ledger for policy and all skills/actors, recording model calls, token usage, FHIR attempts, cost and time separately. | Metering redesign |
| H5 | Submission and finalization | Preserve early-answer versus reserved-final behaviour during extraction. Then test one consistent finalization path with tool authority revoked and a reserved allowance. | Policy revision |
| H6 | Context fit and presentation | Preserve raw FHIR plus decoded text for baseline. Replace byte estimation in a separate change; select tokenizer/provider accounting and fallback. No automatic clinical summarization initially. | Budget experiments |
| H7 | Isolation and external candidates | Trusted in-process policy first. Before arbitrary code/skills, select process sandbox and filesystem/network controls; expose only mediated services. | External policy support |
| H8 | Retries, deadlines and cancellation | No retries in compatibility baseline. Decide retryable errors, bounded retry accounting, hard deadline and worker termination separately. Preserve unscored infrastructure failures. | Operational hardening |
| H9 | Comparison and grading | Freeze harness skills for policy/model comparisons; freeze policy for skill experiments. Separate execution, delivered evidence, citations and clinical quality; no clinical scoring until reviewed rubric exists. | Scored runs |
| H10 | Framework ownership | Adopted: LangGraph for control flow; official MCP SDK for chart-tool transport. Existing OpenAI adapter, FHIR checks and local audit remain. | Implemented |

## Proposed contracts

Names describe responsibilities, not a committed file layout or API.

- `TaskPacket`: question, public patient/snapshot identifier, brief, allowed tools,
  skill descriptions, output contract and declared budget profile. No gold or full
  snapshot allowlist.
- `AgentPolicy`: chooses model requests, environment actions, optional skill calls
  and submission from the task and available observations. May later be a team.
- `SkillSpec`: ID/version, instruction or executable form, activation, input/output
  schema, data permissions, required services and cost/failure rules.
- `EpisodeServices`: metered model gateway, scoped tool gateway, skill invocation
  and read-only budget status. Skills use these same gateways recursively.
- `EpisodeSupervisor`: lifecycle, admission/reservation, termination and exactly one
  accepted submission. Owns credentials, policy enforcement and shared ledger.
- `Observation`: ID, resource/version references, actor recipient, underlying request,
  presentation version, payload and delivery status; separate from retrieved HTTP data.
- `Submission`: answer text, declared citations and termination reason. Mechanical
  validity does not establish evidence support or clinical correctness.
- `Evaluator`: receives sealed answer/trace and private references after execution.

Policy and skill actors receive stable IDs. Every underlying operation has an event
ID and parent skill/action ID. Distinguish model generation, FHIR attempt, transport
retry, skill invocation, delivery, withholding, context request and final submission.
Charge underlying model/HTTP operations once; skill invocation overhead may be a
separate metric. Model-backed automatic setup must also be charged and declared.

Before concurrency, admission must reserve shared allowance atomically. Reconcile
actual provider usage afterwards; record unknown usage on failed calls rather than
assuming zero. Reserve finalization capacity before allowing exploration to spend
it. Actual usage and requested maxima remain different quantities.

## Staged implementation

### 1 Freeze the current behaviour

Capture the public profile, provider mapping, tool schemas and current terminal
semantics. Use synthetic fixtures and a fake provider to describe early answer,
finish signal, eight-turn exhaustion, invalid tool call, oversized evidence, context
overflow, truncated output and infrastructure failure. Reuse existing tests.

Acceptance: current requests, delivered observations and terminal results are
understood without printing real clinical records or calling a paid model.

### 2 Extract the policy and harness services

Move the serial selection/transcript strategy into a baseline policy adapter.
Extract supervision, model access, FHIR access, budget enforcement and logging
behind services. Wrap existing public packet/attachment helpers as declared skills
only if this preserves their behaviour. Keep the UI contract and current case fixed.

Acceptance: meaningful regression fixtures produce equivalent model payloads,
tool requests, observation contents, action/call counts and terminal results.
Event IDs/timestamps may differ. Include a scripted second policy to demonstrate
that the harness does not depend on Luna's loop; this is an interface fixture,
not a new clinical candidate. No prompt, assistance or budget changes in this stage.

### 3 Add explicit accounting and observation provenance

Separate retrieved, delivered and model-included evidence. Add policy/skill version
hashes, actor IDs, nested-operation attribution, remaining budget and finalization
state. Surface a per-turn diagnostic view using the existing trace UI.

Acceptance: invalid requests consume declared allowance, withheld results never
appear in model input, skill-internal requests cannot bypass accounting, private
references remain inaccessible, and repeated reads are measurable. Test shared
reservation semantics before enabling any parallel policy or skill execution.

### 4 Revise one harness policy at a time

Resolve H4–H8 before changing defaults. First candidates: consistent finalization,
token accounting, and deterministic presentation that removes redundant encodings.
Version each profile separately. Test context overflow and cancellation explicitly;
do not label a cooperative Python timeout as a hard process-isolation guarantee.

Acceptance: each change has a stated hypothesis, invariant checks and a comparison
against the compatibility baseline. Skills do not introduce new clinical evidence,
silently repair FHIR queries or gain write access.

### 5 Run controlled development experiments

After clinical task/rubric review, begin with one policy/model and vary 4/8/16 FHIR
action allowances; hold presentation, output allowances and initial packet fixed.
Report model calls/tokens/cost too, since action counts alone do not equal compute.
Then compare individual harness skills, and only later different policy architectures.

Track execution success, delivered evidence coverage, citation validity, clinical
quality, consequential errors, repetitions, latency and resource usage separately.
Repeat runs for reliability; never choose the best answer using the hidden reference.
Freeze a development protocol and keep sibling cases together. The 103 NEJM cases
remain development evaluation, never training; tuning on them is not held-out validation.

Acceptance: a versioned experiment manifest states policy, harness/skills, snapshot,
budgets, provider settings and evaluator. Infrastructure failures remain visible and
unscored; computational limits have their own status. No readiness claim from
structural FHIR validation or fake-provider tests.

## Separate workstreams

Cohort import and patient selection, clinical rubric construction, provider execution,
and harness extraction can be tracked independently. The converted 103-case cohort
does not imply the viewer can select it, and a working harness does not imply valid
clinical grading. Multi-agent execution, KB retrieval and clinical-time simulation
are not prerequisites for the first refactor.

## Literature rationale

- [MedAgentBench §2.4](https://arxiv.org/html/2501.14654v2) uses an eight-round
  orchestrator for short tasks; this supports explicit task budgets, not a universal value.
- [FHIR-AgentBench](https://arxiv.org/html/2509.19319v2) separates retrieval and answer
  metrics and compares interfaces; our tool/skill profile is an experimental variable.
- [AI Agents That Matter](https://arxiv.org/abs/2407.01502) motivates cost-aware comparisons
  and protection against benchmark overfitting.
- [Inspect limits](https://inspect.aisi.org.uk/setting-limits.html) supplies implementation
  precedents for scoped accounting; our clinical failure/grading policy remains separate.

These sources motivate the design. The interface, skill contract and staged sequence
above are project proposals, not claimed literature-validated defaults.
