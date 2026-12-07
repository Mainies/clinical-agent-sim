# Clinical Agent Simulator

[Build a local MIMIC cohort and reusable EHR questions without a model](docs/MIMIC_PIPELINE.md).

This repository contains the simulator, benchmark launchers and synthetic tests. The chart counts and local server results below describe the development workspace. A fresh clone contains no patient datasets, prepared charts, model weights or private grading material.

## GB10 quick start

```bash
git clone https://github.com/Mainies/clinical-agent-sim.git
cd clinical-agent-sim
bash scripts/gb10.sh setup
```

See the [GB10 guide](docs/GB10.md) for prerequisites, model access and benchmark data preparation. To build the optional portable installer locally, run `python3 scripts/package_gb10.py`.

[Run local MedGemma 2 with MedAgentBench, ClinSeek or the FHIR consultation CLI](docs/BENCHMARKS.md).

Start with the [harness probe and prioritised work list](docs/HARNESS_PROBE.md).
It includes the standards review, measured retrieval limits and [eight development questions](config/harness_cases_v1.json).

[Consultation harness](docs/CONSULTATION_ENGINE.md) · [Event contract and offline review](docs/HARNESS_EVENTS.md) · [MIMIC timing audit](docs/MIMIC_TEMPORAL_AUDIT.md)

An independent research project designing an EHR-grounded infectious-disease
consultation evaluation. The first version takes one clinician question, lets
one agent query a real FHIR API over a fixed case snapshot, and returns one
evidence-linked answer. All 103 NEJM cases have been converted and validated against
base FHIR R4. All 103 source-only charts are loaded into local HAPI and checked through its API.
NEJM cases are candidate development-evaluation sources. KB access is disabled.

**The EHR at http://127.0.0.1:8090 now contains all 147 charts in one patient
list, served from one FHIR R4 backend on port 8088.** These are 103 NEJM cases,
43 MIMIC admission snapshots and one Synthea encounter: 11,743 resources in total.
The UI uses common clinical sections and neutral patient labels, with no dataset
selector or source-specific chart tabs. Provenance and evidence boundaries remain
in the underlying records and manifests; all imported bundle bytes are unchanged.

All 147 charts passed API round-trip and cross-chart access checks. The same
scoped MCP tools and agent runner operate on the selected chart. MIMIC snapshots
remain admission-isolated (43 charts from 26 source patients), not reconstructed
longitudinal records. Grading is not implemented.

The [EHR integrity and display review](docs/EHR_TEST_REPORT.md) records fixes for
incomplete charts, response identity, medication/result display and stale refreshes.
Current regression coverage includes 64 Python tests, 26 JavaScript tests,
synthetic HTTP/browser fault injection, and real NEJM/Synthea API checks.

The active NEJM collection is `outputs/nejm-fhir-r4/v0.3-original-data/`: 103 charts,
4,040 resources, zero base-R4 validation errors, and exact supplied field values
verified through the API. Clinical findings and results contain the source JSON fields;
Documentation contains no converter-authored notes. These inputs are previously
prepared case JSON, not verified verbatim article transcripts. Synthea keeps its
original export notes unchanged. See [source-only checks](docs/LOCAL_FHIR.md#source-only-charts).

Open **http://127.0.0.1:8090** while running. Start with
`.venv/bin/python -m clinical_sim.app --start-fhir --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json` from this repository after
installing `requirements.lock.txt` in `.venv`.
See [workspace instructions](docs/WORKSPACE.md) and [local FHIR setup](docs/LOCAL_FHIR.md).

Start with [the design](docs/DESIGN.md), [decision checklist](docs/CHECKLIST.md),
[research candidates](docs/RESEARCH.md), and [data inventory](docs/DATA.md).

The [MIMIC ID proof-of-concept screen](docs/MIMIC_POC.md) now selects 43 admissions
from 26 patients and separates fixed 24-hour evidence from private later-test
timelines. A reviewer-only page is available at **http://127.0.0.1:8092** while
running. Both Luna review stages are logged: 38 blind and 31 private reviews pass
structural/citation checks, with failures retained separately. See the
[capability review](http://127.0.0.1:8092/capability-review.private.html).

The MIMIC charts are included in the same EHR and FHIR backend. Their original
triage fields appear under Clinical findings; laboratory and vital-sign values
under Results; medication history and administrations under Medications.
No clinical documents were generated. Original Synthea documents are retained.
See [conversion and evidence limits](docs/MIMIC_POC.md#live-mimic-ehr-demo).

The agent now runs in **LangGraph**, with the four chart tools served through a
fresh **MCP stdio session** for each question. HAPI remains the FHIR backend.
The existing patient checks, eight-action allowance and reserved final call remain.
See [runtime setup](docs/WORKSPACE.md#langgraph-and-mcp) and the
[current execution diagram](docs/diagrams/agent-control-flow.mmd).

The [technical harness review](docs/HARNESS_TECHNICAL_REVIEW.md) maps the implemented
[components and boundaries](docs/diagrams/harness-technical.svg),
[loop and exit branches](docs/diagrams/harness-loop.svg), and
[state ownership](docs/diagrams/harness-state.mmd). It marks adjustment points and
includes a Patient 147 demonstration prompt.

Start with the [consultation engine and runnable profiles](docs/CONSULTATION_ENGINE.md).
The browser and CLI share a serial policy, scoped tool registry and deterministic
search renderer. See the [FHIR mapping guide](docs/FHIR_IMPLEMENTATION.md) and
[next design decisions](docs/DESIGN_DECISIONS_PENDING.md).

This is a separate Git repository, not a SEAL-ID worktree. The copied datasets
are local, Git-ignored snapshots; the original SEAL-ID inputs are untouched.
Clinical data must not be committed
or uploaded by default.
