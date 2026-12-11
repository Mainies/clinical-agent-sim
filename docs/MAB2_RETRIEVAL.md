# Inspect a MedAgentBench chart and its retrieval cost

After [paired capture](MAB2_AU.md), set `run` to the transfer directory. Open one arm per browser port. Use the project Python environment with the viewer dependencies installed.

```sh
run=outputs/mab2-au/pilot-v2
.venv/bin/python -m clinical_sim.app --frozen-mab2 --cohort "$run/original/cohort.json" --port 8230
# In a second terminal with the same run variable
.venv/bin/python -m clinical_sim.app --frozen-mab2 --cohort "$run/adapted/cohort.json" --port 8231
```

Open [original](http://127.0.0.1:8230/) and [adapted](http://127.0.0.1:8231/). Select the same chart alias on both sides. Compare the observation date, quantity and source coding. A heart rate may move from laboratory to vital signs. Its disappearance from lab trends alone cannot establish a missing measurement. Use the observation search in the agent interface when examining this distinction.

The browser remains chart-only. On a remote machine keep both ports on loopback and use your normal SSH forwarding. The viewer reads the selected publication directly and cannot contact a model through this mode. Omit the flag to use the normal server-backed workflow.

## Check the cost before inference

```sh
.venv/bin/python -m clinical_sim.mab2_retrieval --run "$run" --out "$run/retrieval"
cat "$run/retrieval/review.md"
```

Use a fresh output directory. Keep it private. The diagnostic verifies publication hashes, starts with the patient selected, reads demographics and follows every page for the known benchmark code where applicable. It checks the exact source text in the clinical-list rendering and checks search completeness against the publication. The private reference function runs on returned resources. A dropped result, missing continuation, omitted source text or changed target fails the check. The private JSON contains page hashes and counts.

This deliberately favourable search assumes the correct code. It bypasses MCP transport, context budgets and model decisions. Real agents must find useful queries and choose when to stop. The diagnostic excludes unresolved transfer questions. No prior answers enter the clinical tools.

In the development run, both copies reproduced all 149 resolved targets, including 37 with at least one missing marker. Exhaustive retrieval exceeded eight calls for 21 questions per arm. The maximum was 65 calls. This includes one demographic read on each question. Selective filtering may reduce the count. These counts alone cannot establish whether a question is answerable in eight steps.

## Scope of frozen reads

The same patient gateway and renderer are used with an in-process snapshot transport. The transport supports exact reads and paged searches of Patient and Observation in publication order. Continuation URLs identify local cursors. No request is sent to their placeholder address. The snapshot preserves original server timestamps, including metadata used by the released heart-rate grader.

* Patient searches require the selected `_id`. Observation searches require the selected `patient`. Each returned resource is checked against the snapshot.
* Search pages contain up to ten records. Use the returned continuation link. The first result need not be the most recent.
* Observation filters include `_id`, `status`, exact `code` and `category` tokens with optional system, and case-insensitive display or text prefix via `code:text`. One value per filter. No terminology expansion or sorting.
* For `date`, use a UTC calendar date or an exact offset timestamp against effectiveDateTime. Supported prefixes are eq, ge, gt, le and lt. This point-time convention is specific to this diagnostic transport. It does not implement all FHIR date precision semantics.
* No writes, capability discovery or live server fallback. Test external server conformance separately.

The chart integration builder exercised both viewer API arms, synthetic scoped searches, a paged result and a missing-render regression. This is a self-check. Independent review belongs in the trial record. Existing comparison profiles remain unchanged. To roll back, omit frozen mode and the paired runner.
