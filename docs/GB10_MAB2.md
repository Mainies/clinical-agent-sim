# MedAgentBench v2 on the GB10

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
