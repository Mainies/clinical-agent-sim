# Consultation event contract, version 2

The [harness probe work list](HARNESS_PROBE.md) tracks reproduced limitations,
acceptance checks and the recommended development charts. Start with H1–H5.


The harness should answer a simple review question. **Which chart evidence was in a model request that returned a response, and what happened to everything else?**

A clinician still asks one question. The serial policy still chooses at most one tool per decision. These changes concern the private record of that exchange. They add no candidate instructions, extra calls, scoring rules or clinical actions.

## Boundaries to preserve

| Owner | Responsibility |
| --- | --- |
| Publisher | Supply an immutable, authorised public chart and its scope. Decide which clinical evidence belongs in it. |
| Gateway | Enforce the pinned chart boundary on every read and page. A new importer must pass the same isolation tests. |
| Evidence adapter | Index the exact returned resource identity, version, digest and explicit source clocks. Keep unknown timing unknown. |
| Harness | Own the transcript, budget, serial transitions, rendering, evidence accounting and stop conditions. |
| Policy and provider | Choose an action or answer using the permitted transcript. Translate the request into the configured provider format. |
| Offline reviewer | Reconstruct observable activity without loading the source dataset or contacting a model. Keep retrospective references separate. |

The graph has no MIMIC, NEJM or Synthea branches. Change a source mapping upstream. If a new type of clock needs indexing, change the [evidence adapter](../clinical_sim/evidence.py) and its fixtures. Neither change should require new graph nodes.

## One chart read

```mermaid
sequenceDiagram
    participant P as Policy
    participant H as Serial harness
    participant G as Scoped chart gateway
    participant M as Provider
    P->>H: policy_decision
    H->>G: tool_attempt (charge once)
    alt Infrastructure failure
        G-->>H: tool_failure
        H->>H: Finish unscored
    else Result or recoverable input error
        G-->>H: tool_result with raw response
        H->>H: observation with exact text or withholding notice
        H->>M: model_request with matching observation IDs
        alt Response returned
            M-->>H: model_response with usage when supplied
        else Call failed
            H->>H: model_failure, delivery unconfirmed
        end
    end
```

An invalid argument can be rejected locally before an HTTP request. It still consumes an attempt. A successful empty search, a rejected search, a withheld page and an outage are separate outcomes. The local finish signal consumes no chart attempt. A direct answer can legitimately have no chart reads. The trace reviewer reports that fact without assigning clinical credit.

## Fields and interpretation

Every new JSONL event has a trace version, run ID, sequence starting at one, event ID, actor, kind, Unix time in seconds and monotonic elapsed nanoseconds. Sequence is authoritative for execution order. Only one writer owns each run. Turn identifies a policy decision, call identifies a provider attempt and action identifies a charged chart attempt. Provider tool IDs alone can repeat.

- **started** pins the snapshot digest, public scope, profile, capabilities, component versions and budgets. The browser and CLI additionally record the bundle digest in workspace_context.
- **tool_attempt** identifies the chosen capability, underlying operation, original arguments and remaining allowance. **tool_result** records the returned body, HTTP audit, outcome and evidence index. **tool_failure** records a failed attempt. A result with zero indexed records supplies no individual resource references.
- **observation** records exact prepared text, byte count, digest, withholding flag and next route. The raw page remains private when withheld. Only the limitation message can reach the next request.
- **model_request** records the prepared provider payload and its digest. The harness matches tool output ID and exact content in Chat Completions messages or Responses input. A compound key with unequal multiplicity is ambiguous and gets no attribution. Adapt this matcher explicitly for new provider formats. A rewritten summary cannot inherit exact evidence credit automatically.
- **model_response** records the returned body, usage when supplied and the matching actions. A response confirms a completed exchange. It cannot establish that the model attended to a particular detail, understood it or relied on it. **model_failure** leaves receipt uncertain. A timeout may occur after a remote service received data.
- **retrieval_stopped** records why the tools-off phase began. **finished** records terminal status, counters including failed attempts, and the stop reason. A missing terminal record is an incomplete run. Infrastructure failures remain unscored.

The evidence index preserves available source fields verbatim. An empty source_time means the adapter found no recognised clock. It cannot establish absence of timing elsewhere. Encounter bounds, effective times, issue times, authored dates and local relative offsets keep their original names and precision. The adapter never converts server lastUpdated, trace time or model latency to patient time. A future as-of publisher must enforce availability before exposing counts, searches, reads or page links.

## Check a run offline

From the repository root, supply the directory containing trace.jsonl and result.json.

```sh
.venv/bin/python -m clinical_sim.trace_review runs/emr/RUN_ID
```

The command prints counts, attempts, response call numbers and stop reason without printing chart values or prompts. A successful check means the recorded sequence, selected correlations, payload and resource fingerprints, and terminal counters are internally consistent. It does not authenticate the writer, detect every possible modification, recreate provider inference or establish clinical correctness. Keep both files private. Historical version 1 logs remain readable as JSON. The checker rejects them because they lack the required correlations. Scripted connection checks are outside the consultation contract.

## Regression gates

1. The frozen synthetic request digests must stay identical for the raw baseline unless a deliberate protocol change is versioned.
2. Both entry points must deliver equivalent requests for the same chart, profile and scripted responses.
3. Repeated tool IDs, partial context, invalid input, transport failure, direct answers and exhausted budgets must remain distinguishable offline.
4. New data sources must pass scope, pagination, source fidelity and unknown-time checks. Hold the policy fixed when testing a mapping change.
5. Keep the checker independent of external inference. Add representative failure fixtures before extending the loop.

Run the [verification commands](CONSULTATION_ENGINE.md#inspect-and-verify). The three-source smoke check also verifies the saved trace before deleting its temporary local logs.
