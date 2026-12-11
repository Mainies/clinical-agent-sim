# Can we reuse MedAgentBench questions in an Australian EHR?

[Run the paired Australian chart benchmark on the GB10](GB10_MAB2_AU.md).

Start with a patient already open. Keep the question, source facts and benchmark clock fixed. Compare the source chart with a second copy prepared for [AU Core 2.0.0](https://hl7.org.au/fhir/core/2.0.0/). Before involving a model, check whether the expected answer survives and whether more records can be interpreted using standard codes.

The [task map and grader notes](MAB2_AU_TASKS.md) explain why 150 of 600 questions are candidates. Keep [upstream scores](GB10_MAB2.md) separate. Selecting a patient changes the work, and the slice contains only Patient and Observation. This is US benchmark data throughout. It cannot establish performance in Australian practice.

```mermaid
flowchart TD
  Q[Pinned questions] --> S{Read only within one patient?}
  S -->|No| X[Record exclusion]
  S -->|Yes| P[Select in release order]
  P --> A[Capture source chart once]
  A --> B[Copy with reversible coding repairs]
  A --> C[Compare private reference calculations]
  B --> C
  A --> D[Screen against selected AU profiles]
  B --> D
  C --> E[Review changes, missing evidence and coverage]
  D --> E
```

## Run locally

Follow [benchmark setup](GB10_MAB2.md) through the isolated FHIR launch. Keep that server unchanged during capture. Use the project root in a second shell. The inventory command needs only the pinned checkout. Capture reads loopback and never writes to FHIR. No inference server or API key is needed.

```sh
root=${GB10_ROOT:-$(dirname "$PWD")}
src="$root/benchmarks/MedAgentBenchV2"
py="$root/.gb10/envs/mab2/bin/python"
out="$root/results/mab2-au-pilot-01"
"$py" -B -m clinical_sim.mab2_au --checkout "$src"
"$py" -B -m clinical_sim.mab2_au --checkout "$src" \
  --base http://127.0.0.1:8080/fhir --source-image "$(cat "$root/.gb10/stanford.image")" \
  --per-family 1 --out "$out"
cat "$out/review.md"
"$py" -B scripts/mab2_au_grader.py --checkout "$src" --run "$out" --port 8080 --report "$out/private/grader.md"
```

Use a fresh directory each time. The image identifier is supplied by the operator. Record the runtime image too if using an ARM rebuild. Increase to 30 per family for the full screen. The first N in release order are a development sample. A failed export stays in the denominator. Exit 2 means extraction failed or at least one reference changed or could not be reconstructed. Read the report even then.

To evaluate a revised mapping on the same source, use the following after capture. Omit the sampling limit to inherit it. Replay verifies the source publications, reads only the original arm and never falls back to HTTP. The separate grader still needs the unchanged original server.

```sh
previous="$out"
out="$root/results/mab2-au-pilot-02"
"$py" -B -m clinical_sim.mab2_au --checkout "$src" --replay "$previous" --out "$out"
```

For both arms, prepare the project Python environment and a JDK with Java source execution. Install the pinned public dependencies once with `.venv/bin/python scripts/fetch_validator.py` and `.venv/bin/python scripts/fetch_au_core.py`. Run on the same machine as the captures.

```sh
for arm in original adapted; do
  .venv/bin/python -m scripts.validate_au_core --cohort "$out/$arm/cohort.json" --out "$out/check-$arm"
done
.venv/bin/python -m scripts.mab2_au_report --root "$out"
cat "$out/comparison.md"
```

## What changes in the second chart?

These rules apply to the reviewed benchmark representation only. They never inspect the question or expected answer.

| Source pattern | Derived representation | Reason |
|---|---|---|
| A lone matching shorthand code, display and text of MG, GLU or HEARTRATE incorrectly attributed to LOINC | Keep the token under a benchmark-local example namespace | A local abbreviation cannot safely identify a specific pathology test. Specimen and method can matter. See the [AU pathology profile](https://hl7.org.au/fhir/core/2.0.0/StructureDefinition-au-core-diagnosticresult-path.html). |
| The exact HEARTRATE pattern with the benchmark laboratory category and bpm quantity | Also code LOINC 8867-4 and SNOMED CT 364075005, use vital-signs and UCUM /min, retain the bpm display | The [AU heart rate profile](https://hl7.org.au/fhir/core/2.0.0/StructureDefinition-au-core-heartrate.html) and [R4 vital signs](https://hl7.org/fhir/R4/observation-vitalsigns.html) specify these representations. |
| A recognised case-sensitive UCUM unit string with neither system nor code | Add system and code to the top-level quantity | Preserve numeric value and display. Leave ambiguous units alone. |

No patient identifiers, specimen types, observations, numeric conversions or Australian profile declarations are invented. Other source defects can remain. In particular, changing a coding system **changes system-qualified searches**. The reconstruction checks the original token independent of namespace. Test actual searches separately before a model comparison.

## Reading the results

* Start with review.md. A matching value is a check on our private calculation. A matching missing-value marker can occur when both copies lack evidence. Inspect those separately. The target-code flag means a coding edit touched a resource carrying that code at any date. It says nothing about whether the answer depended on it.
* Keep summary.json with each cohort. The manifest label `mab2-au-v1` identifies the export format shared by both mapping revisions. The summary identifies the mapping revision, code hashes, parent capture and cohort hashes. The initial pilot predates the mapping revision field.
* Inspect profile coverage alongside errors. Newly assessed resources can expose more errors. Unassessed records have no verdict. Offline screening leaves terminology, server behaviour and clinical review outstanding. Follow the [AU Core conformance guidance](https://hl7.org.au/fhir/core/2.0.0/declaring-conformance.html) before claiming support.
* The source arm preserves parsed resource content. JSON formatting and numeric spelling may change. The private change ledger records insertions and previous values and the builder reverses them to check preservation. Never re-upload the slices to derive a new reference time. HAPI may replace metadata used by the heart-rate grader.
* Keep the whole output private, including the question inventory, which contains source identifiers and unresolved questions. Review upstream terms before redistribution. Only the current question and authorised chart evidence belong in a later model request. Never expose the output directory as a tool. Neither cohort is enabled for clinical scoring.
* Keep paired variants and repeated patients together when making development and held-out splits. Freeze eligibility before seeing model results.

## Next experiment

Use private/grader.md to inspect each reconstructed answer and the released grader verdict against the original server. Inspect source evidence, unit meaning and time cutoffs. Check retrieval through the same chart tools in each arm. If a question cannot be answered from delivered evidence, record the reason. Keep the exact same model, question, budgets and initial patient selection across both arms. Report paired gains and losses, evidence retrieval, unsupported citations and infrastructure failures separately. An unchanged chart provides a useful control. A separate experiment can change the tools.

## Development evidence

On 11 December 2026 we used upstream revision `46c93f39bd8679af35790eaaa5dd41bc067024a0` and the [upstream chart image](https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/bin/run_emr.sh) at `jyxsu6/medagentbench@sha256:3fb83d7ed71c5476f9eb6212bd440a909ef7505922bbc757dc488a8fc0701966`. This is engineering development data. The pilot informed the mapping and overlaps the larger transfer screen.

The first question from each family gave five distinct charts. Both copies produced four populated answers and one missing magnesium marker. The released graders accepted all five pairs against the original server. No model was involved.

| Offline AU Core 2.0.0 screen | Source | First mapping | Revised mapping |
|---|---:|---:|---:|
| Patient and Observation resources | 10,567 | 10,567 | 10,567 |
| Selected for a profile | 2,282 | 2,282 | 2,282 |
| With at least one error | 944 | 944 | 927 |
| With at least one warning | 2,282 | 2,282 | 2,282 |
| Assessed as heart rate | 0 | 17 | 17 |
| Heart-rate profile errors, counted by resource | — | 17 | 0 |

The first mapping moved 17 records from pathology to heart rate. The validator exposed the missing required SNOMED CT slice. Replaying the identical original snapshots with that coding removed the 17 errors. The five patient records still fail the identifier invariant. The other 922 affected records have pathology terminology errors. We left 8,285 resources unassessed. Adding fabricated identifiers or guessing pathology codes to improve those figures would undermine the experiment.

Two engineering agents developed the task map, exporter and paired report with integration by the coordinating agent. A separate read-only reviewer checked the pilot against the pinned guide, source publications and grader outputs. These are engineering checks. Clinical review and Australian site data remain outstanding.

### Full read-only transfer screen

The revised mapping replayed all 83 distinct source charts. The original cohort hash and question inventory hash matched the initial capture. All 149 reconstructable targets were unchanged. The remaining question lacks a unique explicit clock. The runner exits with status 2 to keep that exclusion visible. Offline profile validation above covers the five pilot charts only.

| Family | Fully populated | At least one missing marker | Unresolved |
|---|---:|---:|---:|
| Age | 30 | 0 | 0 |
| Latest magnesium | 11 | 19 | 0 |
| Mean glucose | 28 | 2 | 0 |
| Latest glucose | 30 | 0 | 0 |
| Mean heart rate | 13 | 16 | 1 |
| Total | 112 | 37 | 1 |

Three heart-rate questions have one populated window and one missing marker. Thirteen have two missing markers. Retain these as explicit tests of reporting absence. Verify that tool paging and time filtering actually expose the relevant evidence before interpreting a model's response. Age is a useful control because its reference depends on demographics and the benchmark clock.

For provenance, the initial full capture ran while the mapping code was being revised. Its end-of-run code hashes cannot identify the loaded mapping. Use that capture only as the source archive. The revised replay pins implementation files at startup and records the parent summary hash. Use the revised output for analysis.

The released graders queried the unchanged source server and accepted both stored targets on all 149 resolved questions, including the 37 with missing markers. One question remained unscored. This verifies target compatibility only. The next test should exercise actual retrieval from both representations through the same patient-bound tools.
