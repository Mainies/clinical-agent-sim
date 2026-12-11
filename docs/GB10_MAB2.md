# MedAgentBench v2 on the GB10

[Run the paired Australian chart benchmark on the GB10](GB10_MAB2_AU.md).

See the [MedAgentBench Australian transfer screen](MAB2_AU.md) for paired chart capture, task eligibility and AU Core checks.

This port uses Chat Completions, simulated writes, a restricted calculator
and eight serial decisions without feedback memory. Run a small local pilot
first. The question is whether the served
model can retrieve evidence, call the benchmark tools and submit an answer
that the supplied grader can interpret. See the [protocol review](MEDAGENTBENCH_V2_REVIEW.md)
for differences from the paper and our clinical assistant.

Use the repository root for each terminal. By default the **parent** directory
holds the checkout, environments and results. To change that, export the same
absolute `GB10_ROOT` in every terminal. Keep it outside Git. Use the benchmark
chart only, on an isolated host. Never point this runner at the clinical EHR.

## Prepare the benchmark

Install Git, Docker and either uv or Python 3 with venv. If using the portable
installer, unpack with `UNPACK_ONLY=1 bash setup-gb10.sh` from the parent
directory, then enter the new checkout. Skip the general setup for this pilot.

```bash
bash scripts/gb10.sh mab2 fetch
```

This stage needs internet access. It prepares a dedicated Python environment
(resolved versions in `.gb10/mab2.freeze`) and the
pinned source under `benchmarks/MedAgentBenchV2`. The Stanford worker,
ClinSeek databases and hosted OpenAI credentials are unnecessary.

To test the adapter and both graders with synthetic inputs before starting
Docker or the model, run the following from the repository.

```bash
root=${GB10_ROOT:-$(dirname "$PWD")}
MAB2_CHECKOUT="$root/benchmarks/MedAgentBenchV2" \
  "$root/.gb10/envs/mab2/bin/python" -B -m unittest discover -s tests -p 'test_mab2*.py'
```

## Start the benchmark chart

Leave this running in a separate terminal. The first invocation pulls the
Stanford image and records its ID in `.gb10/stanford.image`. Later launches
reuse that ID. Wait for FHIR to answer before starting the pilot.

```bash
bash scripts/gb10.sh fhir
```

Wait for **FHIR ready**. The launcher checks a populated patient search
on loopback, retries during startup and prints recent container logs on
failure. Keep logs local. Ctrl-C stops only the chart created by this launch.
If port 8080 is already occupied, stop the previous benchmark terminal first.

On ARM64 the launcher uses the Stanford AMD64 image as a source of files.
Docker copies its Java application, configuration and benchmark snapshot
into a local ARM64 Eclipse Temurin Java 17 image. The build receives only
a Dockerfile. No host chart directory is mounted. It requires a local Docker
builder with access to the daemon's image store, disk for the copied snapshot
and access to pull the Java base on first use. Subsequent runs reuse the
derived image keyed by the Stanford source ID. Record the printed runtime ID.

No sudo, emulation or privileged installer is needed for this path.
Leave STANFORD_PLATFORM unset for automatic native selection. An explicit
linux/amd64 override runs the original image and requires working emulation
on ARM. Both paths apply the [authors’ JVM settings](https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/bin/run_emr.sh).
Override them with STANFORD_JAVA_OPTIONS if needed. The native runtime differs
from the published image. Verify the pilot on your host before scaling.

## Check the model and run

Reuse a running OpenAI-compatible local server. Inspect its advertised model
ID and set `MODEL` to the exact value. If necessary, change the model port in
the curl command and pass `--port` to both check and run. If your model server
requires authentication, set `MAB2_API_KEY` privately and authenticate the
curl request separately.

```bash
curl -fsS http://127.0.0.1:8000/v1/models
MODEL='replace-with-advertised-id'
bash scripts/gb10.sh mab2 check --model "$MODEL"
bash scripts/gb10.sh mab2 run --model "$MODEL" --suite original --per-family 1
bash scripts/gb10.sh mab2 check --model "$MODEL" --suite new
bash scripts/gb10.sh mab2 run --model "$MODEL" --suite new --per-family 1
```

If using the existing [GB10 serving script](GB10.md), its configured checkpoint
is `google/medgemma-2-26B-A4B-it` in BF16. A4B means roughly four billion
active parameters per token within a 26B model. Verify the actual checkpoint
before describing it as a 4B model. The benchmark command leaves serving
unchanged. Record the checkpoint revision, serving options and image ID
alongside the results, especially when the server advertises an alias.

Each check runs a synthetic calculator and finish exchange and queries the local FHIR server.
Verify that this is the disposable benchmark database before starting.
Inspect `manifest.json`, `episodes.jsonl` and `summary.json` under each
`runs/mab2/` run locally. Check missing responses, invalid
actions, service errors and grader exceptions before interpreting a score.
Keep the original and new suites separate. One task per family is a wiring
check. Increase `--per-family` up to 30 only after reviewing the traces.
Treat inspected examples as development exposure and keep traces out of Git.
The older `gb10.sh medagentbench` launches the original Stanford driver.

## How to interpret a run

This adaptation uses the released tasks, FHIR function schemas and grading
rules. Chat Completions replaces Responses. The prompt points to the supplied
schemas to correct stale names. The calculator accepts basic arithmetic.
Create calls record proposed orders for grading without writing to FHIR.
Later reads cannot see them. Each task starts fresh with at most eight serial
decisions, including an explicit finish. The clinical MCP assistant is unchanged.

The manifest records task IDs, prompt hashes and schemas. Episodes include
tool arguments, delivered results, timings, reported token usage and separate
grading events. Keep the directory private. A private ID check before grading
catches missing or remapped patients but cannot establish chart completeness.

Report coverage alongside success. Invalid actions and exhausted budgets
count as protocol failures. Detected transport and grading errors remain
unscored. Review passes without chart reads. Even a successful GET may return
no relevant rows. Some rules check only the proposed action. New family 1
uses the grader's current UTC date for a lookback. Retain grading timestamps.
The pilot is a prefix of the larger run. Avoid counting those cases twice.

## Review a saved pilot

Run `bash scripts/gb10.sh mab2 report` for the most recent run, or append
a run directory to select an earlier one. This reads local traces, rechecks
invalid arguments with the pinned validators and leaves scores unchanged.
It makes no model or FHIR calls. The report omits chart content, argument
values and free text. Keep raw logs on the benchmark machine.

A missing structured call could reflect generation, truncation or parsing.
Check the stop reason. The original traces did not retain free text.
Repeated calls count identical tool names and JSON arguments, even when
they occurred several steps apart. They are a clue, not proof of a loop.
Only explicit finishes reach the task grader.

## Paired MCP experiment

Keep the model and benchmark FHIR server running. From the repository root,
refresh the dedicated benchmark environment once for the MCP SDK. Use the
same model ID as above. No container rebuild is needed.

```bash
bash scripts/gb10.sh mab2 fetch
bash scripts/gb10.sh mab2 compare --model "$MODEL" --suite original
bash scripts/gb10.sh mab2 report
```

One invocation runs **30 episodes** by default. It selects one task from each
of ten families and runs the same ten IDs in each arm. Use `--suite new` for
a separate comparison on the additional families. Increasing
`--per-family` to 30 runs 900 episodes per suite. Start small.

| Arm | Execution | Model-visible change |
|---|---|---|
| direct | Local Python functions | Existing adapted Chen baseline |
| mcp | MCP discovery and calls, in process | Identical tool descriptions, names, order and schemas |
| mcp-flat | Same MCP server | Observation, condition and procedure searches move fields out of search_params |

The model always uses Chat Completions. The harness is the MCP client. It
discovers the tools and translates model calls into MCP calls. The server
uses the same validators, restricted calculator, simulated orders and FHIR
operations as the direct arm. The flat arm retains the explanation field
and restores the nested arguments for the published tools and grader.
The message log preserves what the model sent. The grading trace uses the
restored arguments. The clinical chart server and its permissions are unchanged.

All arms use the same prompt, eight decisions, no retries, fresh histories
and the same private grader. The SDK requires a newer Pydantic, so rerun the
direct arm in the same environment. Do not substitute a historical score.
This is an adapted comparison, not a reproduction of the paper's model run.

Read the printed comparison or open the local comparison.json. It reports
task outcomes, protocol failures and paired changes. A gain means the second
arm passed where the first failed. Missing or unscored pairs are excluded
and reported. A protocol failure counts as a failed task. Inspect the number
that reached grading alongside the number that passed.

* Direct versus MCP checks transport parity. With identical model inputs,
  investigate discrepancies in traces, runtime failures or sampling.
* MCP versus flat MCP tests the effect of nesting. Fewer invalid calls with
  unchanged success would indicate that a later step still fails.
* Direct versus flat MCP estimates the combined change for this implementation.

Runs use fixed arm order. Server warm-up and nondeterminism can affect results.
Keep the snapshot and serving configuration fixed. Treat these previously
inspected pilot tasks as development examples. Freeze the design before using
held-out patients. A ten-task pilot cannot establish clinical usefulness.

## Inspect individual decisions

Run these in the repository on the GB10. Output includes chart values and
belongs on that machine. No model or FHIR connection is needed.

```bash
bash scripts/gb10.sh mab2 trace --multiple | less
bash scripts/gb10.sh mab2 trace 6 | less
bash scripts/gb10.sh mab2 trace 6 --arm mcp-flat --full | less
```

The first command shows episodes with rejected batches. The second groups
the same task across all available arms. The third includes the system
prompt and unabridged tool replies. Press q to exit. Omit the number for all
families, or give an exact task ID. Use --run followed by a saved directory
to review an earlier run. Only completed episode records are visible.

The viewer reads the assistant messages because rejected batches never
reach the execution trace. It checks proposed argument shapes against the
saved JSON schemas, flags repeats and matches returned results by turn and
call ID. Schema checks are retrospective and cannot establish whether a
rejected action would have succeeded. Older runs retained structured calls
and stop metadata but discarded ordinary assistant text. No grader requests
or private answer keys are displayed.

## Inspect saved runs in the browser

From the GB10 checkout on the authorised desktop, run

```sh
bash scripts/gb10.sh mab2 review --open
```

This reads the latest saved single run or comparison under `$GB10_ROOT/runs/mab2` using the existing mab2 Python environment. Docker, FHIR and the model can stay stopped. Omit `--open` to print the local file address. To select a particular comparison, append `--run /absolute/path/to/comparison`. Point at its parent comparison directory to see all arms together, or at a single arm for that arm alone.

The reader starts on a disagreement when available. Inspect the submitted finish value, proposed arguments, saved schema checks, repeated proposals and matching tool replies. A rejected batch has no executed calls. A step limit alone does not establish a loop. The grader outcome is recorded separately from reviewer judgements. Unscored episodes and missing episodes stay distinct. The logs cannot recover discarded free text, hidden reference answers or the grader's reasoning.

The renderer uses deterministic formatting and schema checks. It makes no model calls and adds no generated interpretation. Original prompts, model proposals and returned chart content may appear verbatim. Only the reviewer writes notes.

Each invocation creates a fresh private HTML snapshot alongside the logs. Regenerate it after additional episodes finish. Large comparisons can take substantial browser memory. Open the file on the authorised machine and keep exported review notes there. No viewer server is needed. The GitHub checkout contains the reader code only. The separate [MIMIC reader](BENCHMARK_READER.md) uses locally prepared MIMIC releases.

## Compare context, output limits and prompt wording

Run this on the dedicated GB10 with the isolated benchmark FHIR service available, the original model downloaded and the existing mab2 environment installed. Finish other model jobs first.

```sh
bash scripts/gb10.sh mab2 sweep --manage-server
bash scripts/gb10.sh mab2 review --open
```

The first command authorises the existing launcher to replace its own model container when the advertised context differs. It starts at 16,384 and leaves the model at 65,536 if successful. It checks the actual model ID and max_model_len via the local models endpoint. A missing or incorrect advertised limit stops the sweep. The FHIR service is unchanged. To restore the original serving limit use `MEDGEMMA_CONTEXT=16384 bash scripts/gb10.sh serve`.

By default the same ten original development tasks run once in each condition, using MCP flat throughout. Select a different fixed interface with `--interface direct` or `--interface mcp`. The existing run and compare commands retain the original adapted prompt and 1,024 output cap. All conditions use temperature zero, thinking disabled, one structured call per turn and eight turns including finish.

| Condition | Served context | Maximum new tokens per turn | Prompt |
|---|---:|---:|---|
| Baseline | 16,384 | 1,024 | Original adaptation |
| A | 65,536 | 1,024 | Original adaptation |
| B | 65,536 | 4,096 | Original adaptation |
| C | 65,536 | 4,096 | serial-v1 |
| D | 65,536 | 1,024 | serial-v1 |

The shorter prompt replaces the extensive planning instructions with serial tool use, patient matching, conditional action and typed submission rules. The clinical question, schemas, simulated writes and grader stay fixed. Compare Baseline→A for context, A→B and D→C for generation, A→D and B→C for prompt. The saved contrasts count gains and losses only for jointly scored tasks. Review exclusions alongside scores. A rejected context request can be unscored, whereas a returned length stop can still lead to a scored protocol failure. A larger server limit does not add evidence to short requests. Fixed order, a single run per cell and previously inspected examples make this an engineering pilot.

### Inspect patient selection

The runner sends the full current episode history, including tool replies, on each successful continuation. There is no separate memory updater, guaranteed patient binding or carry-over between questions. The private grader checks the reference patient's presence after finish. That check does not validate every patient reference used by the model.

In the viewer choose **Patient lookup flags**. Inspect the original demographics, search arguments, returned Patient IDs, proposed references and matching tool replies in order. The offline comparison tracks IDs visible on earlier returned pages, including ambiguous pages. It compares the last path component of common patient and subject arguments. It cannot prove identity, interpret arbitrary identifiers or guarantee detection of mistakes. A changed proposal can be a correction. An absent earlier lookup can be appropriate when the task supplies an ID. A rejected proposal may never have executed. No flags or answer keys are fed back into the model. The same diagnostics work on historical logs where the relevant messages were saved.

Use **Length stop** for generation cutoffs and **Repeated proposals** for identical arguments. Per-turn token counts are shown when reported. Per-condition manifests retain the prompt hash, schema, requested generation limit and advertised server context. Incomplete runs remain inspectable with `review --run /path/to/sweep`. Keep the entire directory and reviewer exports private.

## Run the longer thinking and token sweep

Keep the isolated benchmark FHIR service running and finish other model jobs. From the GB10 checkout run

```sh
bash scripts/gb10.sh budget
```

This starts a background worker and prints the command to follow its private log. Check that log for startup errors, the sweep directory, each episode and the final paired results. Closing the log viewer leaves the worker running. Keep the machine awake. Sites that terminate processes on logout should use their scheduler or a persistent terminal with the foreground equivalent `bash scripts/gb10.sh mab2 sweep --budget --manage-server`.

The launcher may replace its managed model container when the context changes. A successful run leaves the model serving at 131,072 tokens with thinking still off by default. The benchmark requests thinking per condition. To restore 64K afterwards, use `MEDGEMMA_CONTEXT=65536 bash scripts/gb10.sh serve`. If the server cannot allocate 128K, inspect its Docker logs. A smaller context would be a different experiment.

| Conditions | Total context | Max generated per turn | Thinking |
|---|---:|---:|---|
| ref64 | 65,536 | 4,096 | off |
| off4 | 131,072 | 4,096 | off |
| off32 | 131,072 | 32,768 | off |
| think32, think16, think8, think4, think2 | 131,072 | 32,768 down to 2,048 by halves | on |

The default schedules 80 episodes across the same ten original tasks. MCP flat, serial-v1, eight decisions and temperature zero stay fixed. The matched controls distinguish a context change, a generation cap change and a thinking toggle. A fixed ladder retains non-monotonic results. These inspected tasks are development data. Confirm promising settings on unseen tasks. This experiment does not reproduce Google's model-card setup.

The [MedGemma card](https://developers.google.com/health-ai-developer-foundations/medgemma/model-card) describes retaining thinking during tool continuations. Before the first thinking cell the runner checks the calculator exchange and whether varying a synthetic assistant marker changes actual prompt token counts. It tries the reasoning and reasoning_content fields. It stops if neither works or if the probe yields no parsed reasoning. This checks the serving path without asserting exact token placement. Tool-turn reasoning is carried only in the current episode's live requests. The runner saves presence flags and usage. Check server-side logging separately.

Use `bash scripts/gb10.sh mab2 review --open` during or after the run. Regenerate to refresh. Inspect paired wins and losses, exclusions, patient flags, length stops, measured output tokens, model latency and maximum input. Short failures can look inexpensive. Inspect task outcomes alongside medians. A generation cap shares the total context with the prompt and accumulated history. Context rejections and length stops are recorded separately. The budget worker permits up to one hour of HTTP read inactivity per generation.

To continue after interruption, use the directory printed near the beginning of the log.

```sh
bash scripts/gb10.sh budget --resume /absolute/path/to/sweep
```

Repeat any nondefault suite, interface and sampling arguments. Resume verifies the plan, task order and condition manifests, preserves recorded episodes including unscored ones, archives a torn final line and continues at the first unwritten episode. Start a fresh sweep to rerun recorded failures. Keep the source checkout, model weights and FHIR instance fixed throughout.
