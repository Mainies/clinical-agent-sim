# Backbone research shortlist

Reviewed through official documentation, repositories and papers during the
planning chat on 2026-12-02. None was installed or executed for this project.

Current scope is a single-question, read-only ID consultation with internal tool
use through a real FHIR API, a fixed chart snapshot and KB access disabled. See [DESIGN.md](DESIGN.md)
and [CHECKLIST.md](CHECKLIST.md). Event simulation and multi-agent frameworks
below are deferred candidates.

| Candidate | Potential role | Boundary |
| --- | --- | --- |
| [Inspect AI](https://inspect.aisi.org.uk/multi-agent.html) | Agent evaluation, delegation, tools, traces | Clinical state/time remain ours; existing SEAL runner is another starting point |
| [SimPy](https://simpy.readthedocs.io/en/latest/) | Discrete-event clock, delays and resource queues | Supplies mechanics, not clinical rules |
| [PettingZoo AEC](https://pettingzoo.farama.org/api/aec/) | Multi-agent observation/action/termination interface | Optional future RL adapter; no clinical clock |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) | Stateful agent orchestration and persistence | Optional; do not adopt merely to duplicate existing runner capabilities |
| [HAPI FHIR](https://hapifhir.io/docs/getting_started/modules.html) | Real FHIR storage/API/validation | Does not simulate hospital behaviour |

Clinical references:

- [FHIR-AgentEval](https://github.com/YoussefMkst/FHIR-AgentEval): resettable HAPI
  FHIR environment, MCP, task seeding and deterministic validation. Useful task
  structure; documented tasks are appointment/genetic-testing workflows.
- [MedAgentBench](https://github.com/stanfordmlgroup/MedAgentBench): executable
  FHIR tasks built on AgentBench. Inspect external setup/reference-solution
  dependencies before reuse.
- [AgentClinic](https://github.com/samuelschmidgall/agentclinic): doctor, patient,
  measurement and moderator roles, including NEJM cases. Patient-model behaviour
  can affect measured clinician performance; constrain dialogue to frozen facts.
- [ClinEnv](https://arxiv.org/html/2606.02568v1),
  [code](https://github.com/ylin766/ClinEnv): staged EHR timelines and role-specific
  observations. The paper describes injecting previous ground-truth decisions
  into later stages; this differs from action-dependent world evolution.
- [tau2-bench](https://github.com/sierra-research/tau2-bench): additional reference
  for separating environment, tools, interacting actors and evaluation.

Current recommendation: convert and validate one case as FHIR resources, import
into a real FHIR server, then connect thin read-only API tools and a reviewed
question/rubric. Real API interaction is settled scope; server selection remains
open. Consider Inspect as the evaluation runner and MCP as tool transport.
SimPy is unnecessary for the fixed-time first version.
These are design judgements, not benchmarked compatibility findings.

## Consultation interface references

| Source | Interface and budget reported | Implication |
| --- | --- | --- |
| [FHIR-AgentBench](https://arxiv.org/html/2509.19319v2) | FHIR queries or specialized retrieval, optional Python; single-pass/iterative variants; 32k context | Separate retrieval quality from answer quality. Context setting is experimental, not a universal optimum. |
| [MedAgentBench](https://arxiv.org/html/2501.14654) | Nine FHIR search/create functions; 8 rounds | GETs execute, but POST payloads are checked without committing writes in the reported baseline. |
| [FHIR-AgentEval](https://pmc.ncbi.nlm.nih.gov/articles/PMC12919212/) | MCP CRUD over resettable HAPI; 15 iterations; optional specifications/memory | Useful tool/validator design; state mutation is beyond our first scope. |
| [AgentEHR](https://arxiv.org/html/2601.13918v1) | Patient/time/instruction and database tools; 100 turns, 64k context | Historical-label prediction differs from expert-judged consultation quality. |
| [LLMonFHIR](https://pmc.ncbi.nlm.nih.gov/articles/PMC12144420/) | Human question and function calling over prefiltered resources | Latest-only filtering needs review for longitudinal ID evidence. |
| [MCP server concepts](https://modelcontextprotocol.io/docs/learn/server-concepts) | Tools, resources and prompts | Host controls model context; service enforces data visibility. |

Our 8-action budget, lean output allowances and expandable 32k/64k context are
proposed pilot settings, not a literature-validated combination. Candidate KB
and reference tools remain disabled.

Useful next reading: [SimPy event ordering](https://simpy.readthedocs.io/en/latest/topical_guides/time_and_scheduling.html),
[Inspect MCP](https://inspect.aisi.org.uk/tools-mcp.html), and
[Inspect agent bridge](https://inspect.aisi.org.uk/agent-bridge.html).
