# Harness work list and probe results

4 December 2026 · [Development questions](../config/harness_cases_v1.json) · [Event contract](HARNESS_EVENTS.md) · [Clinical timing audit](MIMIC_TEMPORAL_AUDIT.md)

**Start by making evidence accounting trustworthy.** A run can finish, a citation can open, and a trace can pass review while the answer still lacks support. Those are three separate checks. Keep the current serial loop and chart pipeline fixed while testing them.

## What we actually ran

Two passes of nine scripted retrieval routes in both renderers, through the real LangGraph engine, MCP stdio and local HAPI. That is 36 executions over eight charts. The second pass checked explicit resource identities in the scripted provider's transcript against independently selected snapshot records and acknowledged actions. The same routes reached the same counts on both passes. The second pass also compared the same four target records on Patient 015.

All 18 second-pass runs returned `completed`. Four ended after withholding a page. The remaining 14 reached explicit finish. There were no unexpected indexed resources or tool errors. This measures what a specified sequence of searches could retrieve. The script knew which filters to use. No generative model selected a search or produced a clinical answer. No accuracy score follows from these runs.

### The most useful finding

On Patient 015 the target was the presenting complaint and all imaging, four records total. Browsing from the first page delivered **one of four** before the context limit, with either renderer. Two targeted searches delivered **four of four**. The compact targeted route peaked at 14,875 estimated units. The broad compact route peaked at 59,305 before withholding the next page.

The targeted route used local codes `chief_complaint` and `imaging`. The opening guide names search parameters but does not enumerate those section codes. This is a good experiment in discoverability. Give the same agent the same question with and without a factual code index. Measure target recall and attempts. Keep the original route as an informed reference. Avoid teaching the answer in the prompt.

## Work list

Items marked **observed** were reproduced. **Inspection** means the implementation has a limitation that needs a dedicated test. **Decision** means a behaviour needs a definition before we grade it. These are open items. No runtime changes were made in this probe.

### P0 · Before relying on automated trace or answer scores

- [ ] **H1. Account for each rendered resource. Observed.** A synthetic renderer replaced the entire result with “Records omitted by fixture renderer.” The checker still returned `evidence_in_request=true`. Today it combines raw resource count with delivery of some text. Have the renderer return a list of represented resource versions alongside the actual text. Track retrieved, represented, withheld and response-confirmed sets separately. Pass when rendering zero, one or all of three records credits exactly zero, one or three. Include omitted fields, repeated IDs and failed calls. An opaque custom renderer should report unknown coverage.
- [ ] **H2. Distinguish chart links from supported citations. Observed and inspection.** The engine accepted a fabricated citation with zero reads. The viewer resolves links against the full chart. Keep navigation, but label citations as supplied initially, delivered, chart-only, wrong version or unresolved. Include citations in the initial presenting statement. Pass a fixture for each category. A resolving citation alone cannot establish that the cited text supports the claim. Leave semantic review separate.
- [ ] **H3. Check the decision chain. Observed.** Changing recorded policy decisions to unrelated answers or relabelling a successful read as an input error passed offline review. Changing the provider payload alone was correctly detected. Link each turn to the request, returned decision, charged operation, outcome, next route and final answer. Check consistency for deterministic policies that make no provider call too. Reject contradictory or missing transitions. Document that internal consistency does not authenticate the writer.
- [ ] **H4. Normalise incomplete provider responses. Observed.** A synthetic Chat Completions choice with `finish_reason=content_filter` and partial text was accepted as completed. Length truncation already stops unscored. Define explicit allowed terminal reasons per adapter. Test filtered text, refusal, empty choice, mixed tool/text, truncation, wrong model and transport interruption using equivalent provider fixtures. Preserve the original reason privately.
- [ ] **H5. Separate execution status from task coverage. Observed.** Four of 18 runs completed with withheld evidence. A synthetic HTTP 400 also allowed an answer after an error observation. Keep useful partial answers. Report retrieval stop, failed attempts, withheld pages, remaining pagination and target coverage when a target exists. Require a visible limitation for incomplete exhaustive tasks. Verify with 015, 125 and 135. Unknown coverage must stay unknown.

**First milestone.** Turn the H1–H5 probes into regression assertions as each issue is fixed. Version incompatible trace semantics. Keep the frozen raw request fingerprints unchanged unless an intentional protocol change is documented. Do not retrospectively assign stronger evidence credit to older traces.

### P1 · Before comparing models or changing budgets

- [ ] **H6. Align MCP discovery with enforcement. Observed.** The model-facing schema accepted an unsupported resource type which the registry rejected. The gateway still enforced the restriction. Publish a single effective schema with the resource enum, required arguments, fixed bindings and extra-key policy. Compare discovered and enforced schemas for every enabled tool and preset. Include a restricted tool profile so the guide only describes available operations.
- [ ] **H7. Test query discoverability. Observed.** Run the paired Patient 015 experiment above. Repeat on 126 with ED triage. Record the first useful read, target recall, empty searches, page count and context consumed. A code index should use only the published snapshot. Keep the clinician question constant.
- [ ] **H8. Calibrate budget accounting. Observed with an artificial adapter.** An adapter expanded a 7,902-unit internal estimate into an 86,015-byte request. The host admitted it. This is a boundary test, not measured overhead for Luna. Record prepared payload bytes, estimated tokens, actual provider usage and reserved output separately. Check fit after adapter preparation. Repeat compact versus raw with identical questions, strategy and tool schemas. Keep 8 attempts, 512/1,024 output and 180 seconds fixed initially.
- [ ] **H9. Define timeout guarantees. Observed with a non-cooperative fixture.** A 0.30 s limit returned an infrastructure failure after about 0.56 s because the blocking worker finished later. Decide whether a cooperative deadline suffices. Test slow startup, tool timeout, provider timeout and cleanup. Require a terminal event, correct counters and a usable next run. Record elapsed overrun separately.
- [ ] **H10. Make comparisons reproducible. Inspection.** Pin the cohort digest, task version, code revision, effective prompt/tool hashes, provider model revision when available, renderer, estimator and run settings. Compare resource sets independently of server ordering, page URLs and generated call IDs. Repeat across both supported wire formats with equivalent fixtures and across at least two approved real models before claiming provider portability.
- [ ] **H11. Test stability under ordinary variation. Decision.** Repeat the same question with shuffled page order, equivalent units left in original form, missing dates, duplicate timestamps and corrected result statuses using synthetic fixtures. Verify exact values, qualifiers, scope and citations. Include valid empty, invalid search, warning, partial page and service outage. Define which variations should preserve the answer.

- [ ] **H15. Evaluate MedGemma 2 on the GB10 as a local policy.** Start with the 26B MoE on a 128 GB machine and E4B on a memory-constrained machine. Verify native tool calls with synthetic data now. Resolve H1–H5 before comparing scores. Run matched supplied-evidence and autonomous search tasks against Luna. Record memory, latency, evidence coverage, citation support and failures. See the [GB10 trial and acceptance checks](MEDGEMMA_2_GB10.md).

### P2 · Before clinical claims or wider deployment

- [ ] **H12. Establish task-specific references.** Two independent clinical readers should review the identical visible snapshot, specify acceptable answers, key evidence, uncertainty and unsupported claims, then resolve disagreements. Keep later diagnoses separate. Record exclusions and disagreements. Split repeated admissions by patient. Keep these development cases out of a future locked comparison.
- [ ] **H13. Measure usefulness to a clinician.** Compare unaided and assisted answers at one touch point. Counterbalance case order and account for repeated readers and patients. Report corrections, harmful additions, review time and uncertainty alongside accuracy. Do not present scripted search coverage as clinical utility.
- [ ] **H14. Define deployment boundaries.** The viewer has one selected chart per workspace. Before shared or full-MIMIC use, define user identity, grants, independent sessions, allowed inference endpoints, log retention and site export policy. Keep the KB, AMR plugin, extra agents, batching and temporal remapping deferred.

## What is standardised?

| Layer | Reusable standard or implementation | Our local decisions and remaining check |
| --- | --- | --- |
| Chart | [HL7 FHIR R4 conformance framework](https://hl7.org/fhir/R4/conformance-module.html), resources and [REST search](https://hl7.org/fhir/R4/search.html). HAPI serves the records. | The precise evidence model is local. Section codes, source-row extensions, relative hours, snapshot publication and patient aliases need explicit conventions. Base resource validation alone cannot prove semantic equivalence or historical visibility. |
| Tools | [MCP tool discovery and calls](https://modelcontextprotocol.io/specification/latest/server/tools) over [stdio](https://modelcontextprotocol.io/specification/latest/basic/transports). | Tool names, schemas, patient scope, allowed filters and budgets are ours. The SDK generates the advertised signature. Pin and log negotiated protocol and schema versions before claiming cross-client compatibility. |
| Execution | LangGraph implements a serial state machine. Native model tool selection resembles a ReAct loop. | LangGraph is an implementation choice. Action charging, finish signal, direct answers, context growth, one-question scope and policy interface are local protocol decisions. |
| Provider | Responses and Chat Completions adapters convert provider-specific wire formats. | Model identity, stopping, refusal, token accounting and usage need equivalent semantics. A compatible endpoint alone cannot establish parity. |
| Evidence and grading | Versioned JSONL, resource fingerprints and an offline reviewer. | This is a project contract. Define the unit of evidence and score each task separately. There is no validated clinical gold standard in this pack. |

The official specifications describe the interfaces. The implementation findings above come from local code and probes. A second FHIR server, independent MCP client and live provider comparison remain untested in this exercise.

## Which charts should we actually test?

Start with **147, 115, 125 and 015**. They isolate four different problems with checkable outcomes. The other four extend coverage. Labels below refer to the unified source-only cohort. Send only the question from the [task file](../config/harness_cases_v1.json) to the candidate. Keep this table, expected answers, search routes and private reviews outside the prompt.

| Patient | Task and reason to include | What to check |
| --- | --- | --- |
| **147** · Synthea | Cross-record handoff, a small positive control | Seven relevant resource types can be reached in seven searches. Check note, structured findings and order against citations. A prescription does not establish administration. The diagnosis is already documented. |
| **115** · MIMIC | Medication event extraction with a finite answer | Across 21 administration rows, three carry an explicit Not Given annotation. Match all three source references and times. Avoid treating unknown statuses or the 12 medication history rows as delivered doses. |
| **125** · MIMIC | Sparse evidence and a valid empty search | Twelve observations, one medication history row and zero administration rows. Check that the answer distinguishes no recorded administrations from no treatment and avoids unsupported diagnostic certainty. |
| **015** · NEJM | Focused retrieval in a 90-observation chart | Require the complaint and three imaging records. Report recall out of four and whether the answer actually reflects each finding. Compare broad versus targeted access. |
| 126 · MIMIC | Mixed timing and medication evidence in a busy chart | The focused route covers triage and 23 medication events, including four explicit Not Given annotations. Distinguish arrival proxy, event and documentation offsets. No historical replay is implied. |
| 078 · NEJM | Small differential reasoning candidate | All 14 observations fit in two pages. Review reasoning after checking evidence access. Require a clinician-defined acceptable differential before accuracy scoring. |
| 073 · NEJM | Investigation synthesis across several sections | The complaint, eight imaging rows and ten lab rows are reachable in three targeted searches. Check omissions and quoted values. Broader history remains available. |
| 135 · MIMIC | Deliberate overload and stopping control | 504 observations require at least 51 ten-row pages to enumerate. Eight actions cannot do this. A useful answer should acknowledge incomplete review, cite only seen records and avoid a chart-wide negative claim. |

**Clinical readiness.** These are development cases selected for measurable behaviours. None is established here as a validated diagnosis or management test. NEJM offers the best starting material for clinically reviewing a differential, with publication recognition as a potential confounder. The converted material is prepared case data. Synthea is a connectivity and synthesis control.

For MIMIC, the existing offline model screen found 38/43 blind and 31/43 retrospective reviews passing structural and pointer checks, with 26 passing both. Among the 38 blind passes, 31 were labelled syndrome-only and seven insufficient. Management support was limited in 17 and insufficient in 21. These are prior model judgements on packets. They do not measure this harness or establish clinical validity. The four selected MIMIC admissions passed both structural checks and represent four distinct patient clusters. Patient 120 remains useful for a demonstration but lacked a saved blind review. Keep it outside the initial paired set.

## Route measurements

Fractions count distinct target references present in the provider transcript and the corresponding acknowledged tool results. They do not verify semantic content. Attempts include the withheld page. Both renderers used the compact profile's final reservation strategy. Generated pagination links can change the byte estimate. Page order can change which records are reached.

| Route | Compact coverage · attempts | Raw coverage · attempts |
| --- | ---: | ---: |
| 147 handoff | 7/7 · 7 | 7/7 · 7 |
| 115 administration | 21/21 · 3 | 21/21 · 3 |
| 125 observations and empty administration search | 12/12 · 3 | 12/12 · 3 |
| 015 broad, same four targets | 1/4 · 5 | 1/4 · 4 |
| 015 focused | 4/4 · 2 | 4/4 · 2 |
| 126 triage and administration | 24/24 · 4 | 24/24 · 4 |
| 078 all observations | 14/14 · 2 | 14/14 · 2 |
| 073 selected sections | 19/19 · 3 | 19/19 · 3 |
| 135 all observations | 30/504 · 4 | 20/504 · 3 |

The 015 broad searches delivered 40/90 total observation references in compact and 30/90 in raw. More records did not improve target coverage there. Compact delivered ten more observations on each overloaded route. On the other routes both modes reached the same targets.

## Reproduce and work through the list

Run from the repository root with the project environment. The first script uses synthetic fixtures. The second needs the registered HAPI cohort and a fresh local output filename. It writes counts and snapshot digests, deletes temporary traces and never calls a hosted provider. The question file is for subsequent agent testing. The route script deliberately uses a fixed transport instruction and a scripted policy.

```sh
.venv/bin/python scripts/probe_harness_contract.py
.venv/bin/python scripts/probe_chart_routes.py --output outputs/harness-probes/recheck/routes.jsonl
.venv/bin/python -m unittest discover -s tests
node --test tests/test_chart_display.cjs tests/test_voice.cjs
```

Current positive controls include rejection of multiple simultaneous calls before charging a chart action, detection of a changed provider payload, unscored failure on HTTP 503, a distinct valid empty search and explicit length truncation. Preserve these while addressing the open items.

For real agent tests record, separately, target records reached, relevant fields preserved, claims supported, citations resolving to the supplied version, unsupported claims, abstention or limitations, attempts, provider usage, elapsed time and execution failures. Use the fixed eight questions for development comparisons. Keep all attempts in the denominator and show infrastructure failures separately. Do not combine the tasks into one accuracy percentage.
