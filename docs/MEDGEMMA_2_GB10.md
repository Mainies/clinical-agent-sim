# H15 · MedGemma 2 on the GB10

Research note, 4 December 2026. Proposed local model trial. No checkpoint has been deployed or benchmarked on our hardware.

**Recommendation.** Test [MedGemma 2 26B A4B](https://huggingface.co/google/medgemma-2-26B-A4B-it) as the model behind the existing serial policy if the GB10 has 128 GB. Include [E4B](https://huggingface.co/google/medgemma-2-E4B-it) as a smaller comparator. Keep Luna as the existing baseline. Leave FHIR, MCP, the controller and clinical data unchanged.

## Why this release matters

Google reports native tool calling, training with FHIR records and clinical grounding. These selected results come from the [Google model card](https://developers.google.com/health-ai-developer-foundations/medgemma/model-card). The general Gemma 4 26B column helps distinguish medical adaptation from base model capability.

| Evaluation | MedGemma 2 E4B | MedGemma 2 26B | Gemma 4 26B |
| --- | ---: | ---: | ---: |
| MedAgentBench success (%) | 53.3 | 86.3 | 81.3 |
| AgentEHR common F1 | 27.7 | 30.7 | 23.5 |
| AgentEHR rare F1 | 23.3 | 26.5 | 22.5 |
| Google internal FHIR EHRQA accuracy (%) | 95.6 | 95.2 | 94.7 |
| Google internal grounded clinical QA accuracy (%) | 94.8 | 95.6 | 90.8 |

The 33-point MedAgentBench gap motivates testing autonomous retrieval. The near tie on supplied FHIR questions motivates a separate synthesis comparison. Different tasks, prompts, metrics and tool interfaces prevent attributing that gap to retrieval alone. AgentEHR scores also caution against assuming reliable diagnosis. Published results cannot establish performance in our infectious disease charts.

## Which published comparisons can we run?

The [3 December launch post](https://research.google/blog/introducing-medgemma-2-our-most-capable-open-model-for-health-ai-developers/) describes a lightweight harness. The authors of all four plotted benchmarks provide public materials. Access to code, permission to use patient data and reproduction of Google's precise run are separate questions.

| Benchmark | Access checked 4 December | Use here |
| --- | --- | --- |
| [MedAgentBench](https://github.com/stanfordmlgroup/MedAgentBench) | Public evaluation repository and instructions for the distributed FHIR Docker environment. MIT repository licence. Check terms for any reuse of data. | First external reference. Run the original protocol in its own environment. Report a read-only subset or our MCP adaptation separately because the full benchmark includes ordering. |
| [AgentEHR](https://github.com/BlueZeros/AgentEHR) | Public implementation. Authors link [prepared paper data](https://huggingface.co/datasets/BlueZeros/AgentEHR-Bench). Verify applicable MIMIC use conditions before use. | SQL and temporal retrieval comparison. A FHIR translation changes the task. The launch plot uses common-case F1. Rare-case F1 is reported separately. |
| [ClinSeek-Bench](https://huggingface.co/datasets/UCSC-VLAA/ClinSeek-Bench) | Public metadata and [evaluation code](https://github.com/UCSC-VLAA/ClinSeekAgent). Underlying clinical sources require separate credentialed access. | Later site-run comparison. Google's model card specifies no web search. |
| [MedCalc-Bench-Verified](https://huggingface.co/datasets/nsk7153/MedCalc-Bench-Verified) | Public verified subset, listed as CC BY-SA 4.0. | Optional calculation task. Google's example uses isolated code execution. Keep it outside the chart harness. |
| Internal grounded clinical QA and EHRQA text/FHIR | Identified as internal by Google. No public exact test sets verified. | Evaluate grounding on our own fixed supplied evidence. Label it as a separate experiment. |

I did not verify a release of Google's complete run configuration for the four public comparisons. Before comparing absolute scores, pin the benchmark revision, subset, tool interface, prompts, call limits, decoding settings and scorer. Keep any write-capable benchmark isolated from the shared chart server. Never send restricted benchmark records to a hosted comparator without approval.

## Hardware and interface

[NVIDIA lists 64 and 128 GB unified memory configurations](https://www.nvidia.com/en-us/products/workstations/dgx-spark/). Check actual installed and free memory first. Multiplying Google's approximate parameter counts by two bytes gives about 50.4 GB for the 25.2B model and 16 GB for the roughly 8B total E4B model in BF16. These are rough weight estimates. Active parameters per token do not determine resident memory. Allow space for the system, other components, KV cache and serving overhead.

On 128 GB, try BF16 26B, text only, one concurrent sequence and a measured initial server limit of 16k tokens. Increase to 32k if the tokenised workload needs it and memory permits. Record server truncation or rejection separately. On 64 GB start with E4B BF16. Treat any later quantised checkpoint as a separate experimental condition. Google reports validation to 128k tokens for both sizes. Our 32,768–65,536 harness allowance is a byte-based estimate and does not configure the server context.

Use [NVIDIA's single-device vLLM setup](https://build.nvidia.com/spark/vllm) and the [Gemma 4 serving guide](https://docs.vllm.ai/projects/recipes/en/stable/Google/Gemma4.html) as starting references. Exact MedGemma 2 compatibility with the installed GB10 runtime, template and tool parser remains to be demonstrated.

The provider receives messages and tool definitions. The model requests an action. The existing host checks it and invokes one scoped MCP read. The GB10 needs no direct FHIR access. Keep voice, SQL, generated code, images and KB retrieval outside this trial.

## Acceptance checklist

- [ ] Record hardware, free memory, driver, ARM64 serving image digest, checkpoint and tokenizer revisions, licence acceptance under the Google HAI-DEF terms, template, parser, decoding settings and thinking mode.
- [ ] Use a dedicated local process and an approved loopback endpoint or authenticated HTTPS service. The current adapter accepts HTTP only on loopback. For an unauthenticated local endpoint explicitly set CLINICAL_MODEL_API_KEY to the empty string so the process cannot inherit the hosted provider key. Do not load the OpenAI demo environment file. Check the endpoint and model identity before sending any chart. Start headless. Browser connection labels and voice assume OpenAI in places.
- [ ] Try the existing Chat Completions adapter with CLINICAL_API_STYLE=chat_completions, CLINICAL_MODEL_BASE_URL pointing to the approved endpoint ending in /v1, CLINICAL_MODEL_ID matching the served ID, CLINICAL_TOKEN_PARAMETER=max_tokens and CLINICAL_REASONING_EFFORT empty. Disable thinking in the serving template for the first pass and verify it there. An empty reasoning setting only omits the request parameter. Keep model-specific translation at the provider boundary.
- [ ] Run synthetic protocol checks first. Require a structured search call, nested patient parameters, preserved tool call IDs, a follow-up page, a recoverable bad argument, explicit finish, a tools-off answer and correct incomplete-response handling. Test multiple calls are rejected. Never silently parse prose into executable actions. Inspect the offline trace for every path.
- [ ] Measure cold start, peak unified memory, prompt tokens, generation tokens, time to first token where available, time per call, total wall time and failures. Separate host and server timings. Keep the 180-second harness deadline. A slower diagnostic rerun belongs in a separately labelled arm.
- [ ] Resolve [H1–H5](HARNESS_PROBE.md) before trusting automated comparisons. Preserve the baseline profile, prompts and trace semantics. Report any template or adapter differences.

## First comparison

Use the [development questions](../config/harness_cases_v1.json). Start with 147 for handoff, 115 for withheld doses, 125 for uncertainty and 015 for targeted retrieval. Run each model in two conditions.

1. **Supplied evidence.** Give identical, frozen, cited chart excerpts and a common answer budget with tools disabled. Have a reviewer select excerpts from the public snapshot without later answers. Check factual accuracy, omissions, uncertainty and citation support. This experimental condition still needs a fixture runner.
2. **Autonomous search.** Give the same clinician question and ordinary opening context. Allow the existing eight serial attempts, 512 intermediate tokens and 1,024 reserved final tokens. Record direct answers separately because they have a smaller allowance. Measure retrieval coverage, unsupported claims, invalid calls, withheld pages and completion time. Keep local code hints identical across models.

Use three fresh runs per question and condition for a first variability check. That is 24 runs per model for the four-question pilot. Keep hosted comparisons restricted to approved data. Review outputs blinded to model where feasible. Report paired case-level results and all failures. This sample is for engineering decisions. It cannot support a clinical superiority claim.

Promote the GB10 model to a routine development option only after the protocol checks pass, requests remain within the approved deployment boundary and the serial loop works within its recorded limits. Decide whether to change the default after examining paired results. If synthesis is good but autonomous retrieval is weak, test tool discovery under H7 before adding orchestration.
