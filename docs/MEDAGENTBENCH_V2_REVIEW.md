# What MedAgentBench v2 tells us about the EHR harness

The strongest reason to test the interface first is Figure 5. With GPT-4.1 held fixed, the authors changed how the agent received instructions, called tools and returned answers. Success improved on both task sets. The study leaves open how much of that improvement came from finding evidence, following instructions or satisfying the grader.

Source material includes [Chen et al., PSB 2026](https://doi.org/10.1142/9789819824755_0025), the [proceedings paper](https://psb.stanford.edu/psb-online/proceedings/psb26/chen_eric.pdf) and the [released implementation at 46c93f3][code]. This is a source review. All percentages below are the authors’ results.

| GPT-4.1 comparison, Fig. 5 | Earlier agent | Revised agent |
|---|---:|---:|
| Original 300 tasks | 58.3% | 91.0% |
| Additional 300 tasks | 64.33% | 88.67% |

The separate **98%** result (§3.2) follows feedback on examples from the original task families. The paper describes holding out remaining examples for evaluation. Reconstruct the split and rerun both conditions on identical IDs before attributing seven points to memory. Figure 2 compares historical models and answers a different question.

## Walk through one decision

The [released loop][agent] takes an instruction, optional context, system instructions and tool schemas. It requests one action at a time, validates arguments, executes the tool and appends the result under its call ID. The model sees the accumulated history on its next decision. A call to `finish` supplies the answer. The [collector][collect] can process different tasks concurrently while calls within a task stay serial.

| Paper section | What changes in v2 | What to test here |
|---|---|---|
| §2.1 Instructions | The prompt spells out prerequisites, conditional branches and expected output shapes. | Add a short task contract describing time, eligibility and unknowns. Hold the tools fixed. Check whether the model acts when a prerequisite is missing. |
| §2.2 Tools | Named resource operations hide HTTP construction. The agent can calculate, submit writes and finish. The paper notes different result limits for agent and grader. | Keep patient scope and paging in our MCP server. Expose truncation, units and dates. Check that the target evidence was actually obtainable. Use bounded arithmetic if needed. |
| §§2.3, 3.2 Feedback | An additional model turns an error, instruction and expected answer into guidance for future tasks. The [split script][split] samples IDs within task numbers. It does not enforce patient separation or select by observed error. | Keep [within-consultation evidence](../clinical_sim/working_memory.py) separate from learned instructions. Defer feedback. Any later rule must come from development cases, be reviewed for leakage and frozen before evaluation. |
| §§2.4, 3.3 New tasks | Model-proposed tasks underwent physician review. Ten selected templates each yielded 30 patient substitutions on the existing environment. | Report results by template and patient. New instructions test some transfer. A new hospital, new chart distribution and clinician usefulness remain separate questions. |
| §§3.1, 3.4 Scoring | The [wrapper][wrapper] reconstructs task history for programmatic checks. Failures include misunderstood order semantics, a missed medication and wrong answer cardinality. | Preserve the upstream verdict. Annotate whether evidence was reachable, retrieved, delivered, interpreted correctly and expressed in the required format. Allow unknown cause. |
| §3.5, Table A2 Efficiency | The authors measure tokens, calls, latency and cost. | Record prompt and generated tokens separately, wall time, tool calls, retries and stop reason. Separate model warm-up on GB10. |
| §4 Clinical transfer | Explicit tasks and strict checks make automated scoring feasible. | Test whether a clinician can verify the result against source rows. A correct sandbox order alone gives no evidence about supervision, usability or patient benefit. |

One useful edge case is a task with two requested values and no matching records. A scalar missing-value marker can fail the upstream grader even when the lookup was correct. Conversely, a matching empty answer can hide a stopped loop. The released agent can fall back to an empty list after exhausting its budget or receiving no tool call. Record explicit finish, early exit and exceptions separately. Reconcile the scheduled IDs with the files counted by the [scoring script][score]. Report missing runs and infrastructure failures separately from scored clinical errors.

## Which agent is being measured?

| Path | What the model controls | What a score means |
|---|---|---|
| [Stanford launcher on GB10](GB10.md) | Text actions through the original driver, eight native rounds, separately staged Stanford grader | Original benchmark under the recorded local model configuration |
| [Local Chen port](GB10_MAB2.md) | Chat Completions, serial structured tools, simulated orders and restricted arithmetic | Adapted benchmark with separate protocol, retrieval and grading outcomes |
| Released Chen v2 | OpenAI Responses function calls, temperature zero, parallel calls disabled, eight decisions including finish | Performance under the v2 task files, tools, prompt, feedback condition and grader |
| [Our consultation](../clinical_sim/graph_runner.py) | Patient-scoped, read-only MCP calls against a fixed chart. The focused profile allows eight attempts plus a reserved answer opportunity. | Evidence retrieval and synthesis in the clinician-facing EHR |

The v2 tools use Python functions over FHIR. MCP is our transport choice. A [create tool][create] issues HTTP POST, so run upstream tasks only against an isolated disposable benchmark service and verify whether that service persists writes. Preserve or reset baseline state between comparisons. Never connect these tools to a clinical endpoint.

The released collector selects GPT-4.1 and the [feedback path][memory] also depends on OpenAI. For a private MedGemma run, disable feedback and verify the serving protocol, schema support, call IDs, finish arguments and stop handling with synthetic fixtures first. If translating Responses to Chat Completions, label that run as a port, record the translation and compare a fixed trace through the original grader. Changing a base URL alone does not establish equivalence. Check that both task sets and their matching graders are actually staged. The original Stanford launcher does not establish v2 readiness.

## First experiment on GB10

1. Run the [two local Chen pilots](GB10_MAB2.md). Inspect one lookup, one calculation and one conditional action if available. Confirm grading and reset behaviour before scaling. Keep native scores in their own table.
2. Select read-only development questions with known source rows across short and long charts. Verify reachability with [scripted navigation](../clinical_sim/view_eval.py). Flag ambiguous or inaccessible items before inference. Keep siblings and repeated patients together when splitting.
3. Pair each question across three conditions. Give the model the minimal visible source rows directly, let it search the chart with the current harness, then repeat search with the explicit task contract. Construct direct evidence from published chart rows only. Keep private keys, labels and grader traces out of every request.
4. Freeze checkpoint, serving template, decoding, answer budget, chart snapshot and scoring rule. Record the actual context delivered, including truncation. Compare paired outcomes by task family, chart size and patient. Record discordant pairs and denominators. Treat small pilots as descriptive.

The direct-evidence condition estimates performance when the evidence is easy to find. A drop during search can also reflect distraction, representation or budget exhaustion. Inspect the trace before assigning a cause. If needed, add a fourth condition with the same distractors and the target rows highlighted. This separates locating evidence from reading a long chart more cleanly. Keep the clinician review of usefulness separate from all four automated scores.

[code]: https://github.com/ericoericochen/medagentbenchv2/tree/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2
[agent]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/agent.py
[collect]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/scripts/collect_agent_responses.py
[split]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/scripts/train_test.py
[wrapper]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/wrapper.py
[score]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/scripts/calculate_evals.py
[create]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/tool/medication_request_create.py
[memory]: https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/scripts/run_memory.py


## What the grader can miss

In a local diagnostic, a reviewer exercised all 20 released rules using a
synthetic patient, empty searches and a fixed `[-1]` finish with no agent
reads. New families 4 through 8 accepted that trace under those conditions.
This is a property of the rules on an artificial fixture. It gives no estimate
of model accuracy. Track passes without retrieval, then inspect whether the
delivered evidence justified the decision. An appropriate decision to take
no action can look identical to a guess in the final chart state.
