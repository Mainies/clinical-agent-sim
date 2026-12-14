# Paired MedAgentBench runs on the GB10

One question, one selected patient and one autonomous clinical agent per chart version. The experiment changes the coding of a fixed Patient and Observation snapshot. Both arms use our clinical tools and the same numeric answer format. Use the [original benchmark runner](GB10_MAB2.md) separately for its own tools and patient search.

## First run

From the repository root, use the same absolute `GB10_ROOT` in each terminal if you override the default parent directory. Transfer source code through Git. Recreate charts on the GB10. No private MIMIC data, cloud key or model download is needed to prepare and inspect the benchmark.

In terminal one, start the existing isolated benchmark FHIR service if it is down. Wait for **FHIR ready**. Leave it running for capture and native grading.

```bash
bash scripts/gb10.sh fhir
```

In terminal two, install the dedicated Python 3.12 environment and verify the pinned upstream checkout. Setup uses the network for public dependencies. It leaves the previous benchmark environment alone. Run the five-question pilot first.

```bash
bash scripts/gb10.sh mab2-au setup
bash scripts/gb10.sh mab2-au prepare
bash scripts/gb10.sh mab2-au check
```

* **prepare** captures each patient once, writes both chart versions, compares reconstructed references and checks them against the released graders on the source server. Inspect capture/review.md and capture/private/native.md. Use verify to repeat only the native check. The run command requires a successful verification record matching the capture. Repeated verification, retrieval checks and grading write numbered reports.
* **check** verifies pair integrity and exercises a deterministic search with known codes. Read retrieval/review.md. The search can use more calls than an agent gets. It measures accessible evidence. It does not measure model ability.
* **view** is optional. Browse one version on this machine at http://127.0.0.1:8091 and stop with Ctrl-C. To inspect the source use `--arm original`. The viewer stays chart-only.
* **validate** is optional and can take time. It needs a local JDK and uses the pinned AU Core 2.0.0 packages. Use `--fetch` once to install public validator dependencies. Later runs can operate offline. Read capture/comparison.md for profile coverage, errors and warnings.

```bash
bash scripts/gb10.sh mab2-au view
bash scripts/gb10.sh mab2-au validate --fetch
```

## Model run

Reuse the existing local MedGemma service if it is already running. Otherwise start it with `bash scripts/gb10.sh serve`. That command manages the existing GB10 model container. The paired runner itself never restarts services. It defaults to the managed MedGemma 2 26B A4B checkpoint on port 8000.

```bash
bash scripts/gb10.sh mab2-au run
bash scripts/gb10.sh mab2-au grade
```

This runs ten consultations for the five pilot questions. Each arm gets a fresh patient-bound MCP session. The clinical loop makes one tool call per decision. It operates on the immutable capture, so reloading HAPI cannot change the observation clock. Nothing is written back. The candidate receives the question, clock, chart counts and a bounded alphabetical observation code directory. The directory is independent of the question. Scoring reads private targets after inference. Host traces and all outputs must stay private.

To resume the same configuration append `--resume` to run. Completed wrong or malformed answers are retained. An interrupted attempt without a terminal record needs inspection. Use a new `--trial NAME` for another model or configuration. Set `--model ID --base http://127.0.0.1:PORT/v1` to match a separately served local endpoint. Pass the same trial name to grade. The two recognised MedGemma 2 IDs request thinking off. Other model IDs may require different serving options. A checkpoint name alone cannot establish which weights or serving flags were used. Retain the GB10 model revision and server configuration with the run.

## Full transfer

Before a new experiment, [check the source and Python environment](RELEASE_CHECK.md) and keep the manifest with the trial. Resume compares the implementation hashes of every Python module in `clinical_sim`. Finish interrupted trials using their original checkout and environment. A later checkout can review the saved results offline.

```bash
bash scripts/gb10.sh mab2-au prepare --full
bash scripts/gb10.sh mab2-au check --full
bash scripts/gb10.sh mab2-au run --full
bash scripts/gb10.sh mab2-au grade --full
```

On the reviewed image this selects 149 question pairs, or 298 consultations. One ambiguous clock stays excluded. Inspect actual counts on your image. For a smaller sample add `--limit 10 --trial first-ten` to run. Sampling rotates through families. The pilot overlaps the full set. Never pool them as independent observations.

## Compare tasks and inspect a changed question

From the GB10 checkout, run the following on a saved full trial.

```bash
bash scripts/gb10.sh mab2-au review --full
```

Open [the paired report](http://127.0.0.1:8092/) in a browser on the GB10. When connected remotely, forward port 8092 through your SSH session. The command prints each task’s pass count, scored denominator and percentage for both chart versions. Select an AU gain or loss count, then a question ID. Each column shows the submitted answer, stop reason, tool arguments and rendered evidence. Expand the messages for a model call to see the actual input. Call numbers align the two runs by position and can represent different actions.

The report reads existing results locally. It needs neither the FHIR server nor the model service. For a named experiment or model run, pass the same `--name` and `--trial` as at inference. Use `--summary-only` for terminal output or `--port` to change the listener. The report shows the results available at launch. Restart it to pick up new consultations.

### Evidence audit

Select **Inspect evidence and retrieval failures**. The first visit replays scored traces locally. The terminal option `--summary-only` prints the same aggregate counts. A question can appear under several filters. Choose a question to inspect both traces, the opening messages, the first recorded difference after opening and the records that reached each model. A difference identifies a place to investigate. It cannot establish the cause of the outcome.

| Flag | Interpretation |
|---|---|
| Pass without successful lookup | The submitted answer passed with zero successful chart calls. A successful empty search counts as a lookup. |
| No matching record | At least one value was expected and a returned model request never contained a matching source. An all-empty reference is excluded from this flag. |
| Earlier only | At least one matching source reached an earlier model call and none reached the last call that returned a response. |
| Invalid request | At least one tool attempt failed input validation. The model may have recovered. |
| Withheld or incomplete paging | A result exceeded the context budget, a continuation was left unopened or a requested view was partially delivered. |
| Format error or incomplete run | The answer failed the numeric contract or the run stopped before producing a usable answer. Inspect the terminal error alongside the tool choices. |
| Audit unavailable | The trace was missing, incompatible or failed replay or binding checks. Its recorded score stays visible. |

For age, a match requires a full birth date. For measurements it requires a represented source with the benchmark code. The audit counts distinct source references delivered to requests that received a provider response. Code matches alone tell us nothing about the correct time window, aggregation, completeness or whether the agent used the record. Review the returned values and timestamps in the selected trace. This audit checks internal consistency against the saved trial. Source and answer-key verification remain separate capture checks.

## Inspect a result

Private files live under `$GB10_ROOT/runs/mab2-au/{pilot,full}/default/`. If GB10_ROOT is unset, start in the parent of the repository. Use `--name NAME` consistently across stages for a fresh capture directory.

| File | What to inspect |
|---|---|
| capture/private/native.md | Did the original rules accept the reconstructed targets? |
| retrieval/review.md | Could a deterministic reader recover the evidence and how many pages did it take? |
| trials/medgemma/plan.json | Model settings, code hashes, questions and limits |
| trials/medgemma/review.md | Paired results, missing markers and failures |
| trials/medgemma/traces/ | Actual model requests, tool results and stop reasons |
| trials/medgemma/native.md | Original grader verdict on each unedited candidate response |

Local grading requires a bare numeric JSON array. Native grading uses the released rules against the **original** isolated server with an empty write history. Keep it unchanged and specify `--fhir-port` on prepare, verify and grade if different from 8080. A correct value alone cannot establish how the agent obtained it. Check the trace before attributing failures to the model, representation or retrieval budget.

The [mapping and development results](MAB2_AU.md), [task selection](MAB2_AU_TASKS.md) and [retrieval checks](MAB2_RETRIEVAL.md) describe limitations. These remain US development questions. Australian site validation, simulated writes, direct evidence controls and a matched comparison against the original agent loop are separate work.

To revert, stop the optional viewer and return to the existing `gb10.sh mab2` commands. No source chart, frozen comparison profile or model container needs restoring.

## Engineering verification

Separate builders implemented chart access, inference and grading. The coordinating agent assembled and tested the launcher. An independent reviewer inspected a synthetic 11-result exchange through the browser API and MCP. Both arms rejected a different patient and delivered the last result only after following the page cursor. The reviewer also reproduced a truncated Gemma response being retried, then verified that the fix preserves the terminal stop on resume.

A local Python 3.12 rehearsal used the official chart container, both offline profile screens and a scripted loopback endpoint. The endpoint read the selected patient and deliberately returned a wrong number. All ten pilot consultations completed. Resume issued no further inference requests and local verdicts agreed with the released rules. These checks exercise the software. Actual GB10 execution, inference quality and clinical validity remain unverified.
