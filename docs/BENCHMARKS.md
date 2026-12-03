# MedGemma 2 benchmark setup

Start with the synthetic probe on the GB10. Run MedAgentBench next. ClinSeek needs the credentialed data build first. Keep each upstream environment separate from the simulator virtual environment.

| Run | What selects the next action | Interface | Limit |
|---|---|---|---|
| Our consultation | Existing serial policy | Patient-scoped MCP reads | Eight attempts and a reserved final answer |
| MedAgentBench | Stanford driver and MedGemma text responses | Benchmark FHIR requests, including writes | Eight native rounds |
| ClinSeek text | ClinSeek driver and MedGemma structured calls | Native EHR MCP, browser disabled | Up to 200 rounds, potentially several calls per round |

These are three different experimental conditions. Only the model is shared. Keep native scores separate. A matched comparison through our serial controller still requires task and observation adapters. No Google score has been reproduced.

## Layout and installations

Run simulator commands from clinical-agent-sim using its installed Python environment. The default root is the directory containing the checkout. Pass --root /approved/path to use another location. On a secure host keep all outputs, logs and executed notebooks on approved storage with restricted permissions. Avoid synced desktop folders.

```text
ROOT/
  clinical-agent-sim/
  benchmarks/MedAgentBench/              separate Python 3.9 environment
  benchmarks/ClinSeekAgent/              separate driver and MCP environments
  models/                                local checkpoint snapshots
  data/benchmarks/clinseek/
    text/ClinSeek-Bench_text.json
    ehr_bench/database/patient_*.db
  runs/{medagentbench,clinseek}/          one private directory per invocation
```

```sh
python -m clinical_sim.benchmarks fetch
python -m clinical_sim.benchmarks status
```

Fetch installs only the two pinned source checkouts. Existing checkouts must match their pins. Status checks source revisions and required file presence. Missing inputs give a nonzero exit. It does not start services or read chart contents.

## Serve the model

Accept the [checkpoint terms](https://huggingface.co/google/medgemma-2-26B-A4B-it) and stage an immutable snapshot through your approved model download process. Record its commit as REV. In an ARM64 GB10 serving environment with compatible [vLLM Gemma 4 support](https://docs.vllm.ai/projects/recipes/en/stable/Google/Gemma4.html), run the following from this repo.

```sh
bash scripts/serve_medgemma.sh /absolute/path/to/checkpoint
```

This is a starting configuration for a 128 GB GB10. Verify available memory, tokenizer, tool parser and template locally. BF16, one sequence, thinking off and 16k context are initial choices. ClinSeek can exceed this quickly. Measure rejected requests and choose a larger fixed MEDGEMMA_CONTEXT before a formal run. Record the serving image digest, actual context and checkpoint alongside results.

From the simulator environment on the same host, test plain text and a synthetic tool round trip.

```sh
python -m clinical_sim.benchmarks probe
```

The probe checks the advertised ID and responses. An alias cannot attest to weights. The existing consultation CLI also accepts --medgemma alongside --bundle and --question. That option ignores hosted model settings. Browser defaults are unchanged.

## MedAgentBench

Follow the [Stanford installation](https://github.com/stanfordmlgroup/MedAgentBench/tree/99260117137b09f04837a8c18d18a1107efa55ae). Obtain [refsol.py](https://stanfordmedicine.box.com/s/fizv0unyjgkb1r3a83rfn5p3dc673uho) separately, review it and place it under src/server/tasks/medagentbench/ in the upstream checkout. Keep it untracked. Check the Docker image architecture on GB10 and record the image digest.

Use a disposable, isolated benchmark environment without access to clinical services. The native worker handles model-directed requests and can write. Restrict network access at deployment. Never point it at the shared chart server. Reset the benchmark database between experiments.

In separate terminals run the disposable FHIR server and one upstream worker. Run the second command from MedAgentBench with its own dependencies active.

```sh
docker run --rm -p 127.0.0.1:8080:8080 jyxsu6/medagentbench:latest
python -m src.start_task -a -s medagentbench-std 1
```

From the simulator, with REV set to the actual checkpoint commit, the following launches the full assignment. The launcher creates a private JSON assignment with a single local HTTP agent. No upstream YAML edits are needed.

```sh
python -m clinical_sim.benchmarks medagentbench --python /path/to/stanford-env/bin/python --revision "$REV"
```

Retain worker logs. Inspect results/medgemma2/medagentbench-std/ alongside those logs. The upstream eval.py catches grader exceptions and returns false. Flag affected cases as unscored infrastructure failures in our analysis and preserve the original output.

## ClinSeek text

On the credentialed machine follow the pinned [data preparation and strict runtime checks](https://github.com/UCSC-VLAA/ClinSeekAgent/blob/dd6d2460215fa289402f3329709a0647fdf7d0aa/docs/ClinSeek-Bench_text_data_prepare.md). Set CLINSEEK_DATA_ROOT to ROOT/data/benchmarks/clinseek. Use the released text manifest, MIMIC-IV 3.1, ED 2.2 and Note 2.2. Keep references private. Audit retrospective admission text separately before considering these charts for prospective evaluation.

Install the upstream driver and EHR MCP dependencies separately. From ClinSeekAgent in its MCP environment, run the following with CLINSEEK_DATA_ROOT exported.

```sh
bash scripts/run_ehr_mcp.sh
```

From the simulator run a single question first. Omit --limit only when ready for the entire manifest. The pilot is a prefix for debugging and has no representative performance interpretation.

```sh
python -m clinical_sim.benchmarks clinseek --python /path/to/clinseek-env/bin/python --revision "$REV" --limit 1
```

The launcher checks selected database filenames, sets concurrency to one and runs the upstream agentic driver. It disables browser tools and requests thinking off. Keep outbound traffic disabled. The launch script alone cannot enforce network isolation.

From ClinSeekAgent in its driver environment, set RUN to the printed absolute run directory. For the pilot set MANIFEST to "$RUN/pilot.json". For a full run use the original text manifest. Check completeness before interpreting the native score.

```sh
python scripts/check_results_complete.py "$RUN/results/results.jsonl" --expect 1
python clinseekagent/scoring/score_text.py --results "$RUN/results/results.jsonl" --benchmark "$MANIFEST" --output-dir "$RUN/scores"
```

Use the actual expected count for a full run. Preserve incomplete cases and report coverage, failures and clinical scores separately. The launcher records revisions, input hashes, settings and process status in launch.json. Successful process exit alone never assigns a clinical score.
