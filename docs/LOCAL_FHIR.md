# Local FHIR conversion and API pilot

## Unified EMR

Current entry point: `http://127.0.0.1:8090`, FHIR `http://127.0.0.1:8088/fhir`.
`outputs/ehr-fhir-r4/v0.1-source-only/cohort.json` registers all 147 charts in one
patient list. There are no dataset groups or dataset-specific chart tabs.

Registration was performed by `clinical_sim.consolidate`: 103 NEJM bundles,
43 MIMIC bundles and the original Synthea encounter, all byte-for-byte unchanged.
The common server already held NEJM; 44 missing charts were added with conditional
creates to avoid overwriting resources. All 147 charts (11,743 resources) passed
source hash checks, API round trips and cross-chart access rejections through
Workspace/FhirAccess. See `outputs/ehr-fhir-r4/v0.1-source-only/api-check/report.json`.
64 Python tests and 26 JavaScript tests passed. Browser switching and common
clinical sections were checked across all three inputs. No external model calls.

```sh
.venv/bin/python -m clinical_sim.app --start-fhir \
  --cohort outputs/ehr-fhir-r4/v0.1-source-only/cohort.json --runs runs/emr
```

The source-specific conversion records below remain for provenance. Their old
standalone app/server ports are historical; use the unified EMR above.

## Source-only charts

Updated 2026-12-03. The active NEJM viewer at `http://127.0.0.1:8090`
serves all 103 charts from `outputs/nejm-fhir-r4/v0.3-original-data/cohort.json`
through HAPI on 8088. The old conversion artifacts and server resources are
retained for provenance, but are outside the active viewer and agent allowlists.

The revised mapping contains 103 Patient resources and 3,937 Observations.
Demographics preserve supplied values in source extensions; narrative case fields
appear as labelled panels under Case data, and laboratories under Results. No
clinical documents or imaging reports are authored. Unknown age units, dates and
statuses remain unknown. The input is the copied case JSON: this audit does not
establish that earlier extraction matched the published NEJM article verbatim.

Checks: all 103 source hashes unchanged; full allowlisted source-field equality;
zero base-R4 errors (17,974 warnings and 9,418 informational messages); all 103 API
round trips passed and cross-chart requests rejected. Warnings remain and base-R4
conformance does not establish clinical validity. No external model calls.
See `outputs/nejm-fhir-r4/v0.3-original-data/roundtrip-check/report.json`.

Synthea required no clinical-data changes. Its ten-resource slice was rebuilt from
the three original exports and compared exactly, including original note/report
attachments. Only reference normalization, transaction envelopes and export meta
removal are allowed. Live API reads and a scripted harness check also passed.
See `outputs/synthea-fhir-r4/v0.1/encounter-001/source-only-audit.json` and
`source-only-api-check/report.json`. Its notes are Synthea-generated source data,
not documentation from real patients or additional LLM augmentation.

Regression checks: 62 Python and 27 JavaScript tests passed, including source
changes, added clinical text, private-label isolation and missing age units.
The older NEJM conversion descriptions below are historical, not the active mapping.

## Synthea encounter compatibility pilot

Tested on 2026-12-03. A separate Synthea encounter is loaded at
`http://127.0.0.1:8089/fhir`, with its viewer at `http://127.0.0.1:8091`.
The source-only NEJM collection uses 8088/8090. Both use the same application code
and read-only FHIR gateway; each has a separate server database and snapshot allowlist.

The encounter was selected from the local `FHIR_EMR/synthea_sample_data_fhir_latest`
export: among explicitly infection-coded encounters with at least one Observation
and MedicationRequest, choose the smallest encounter-linked resource count, then
source filename and encounter reference. This selects a streptococcal sore-throat
encounter. Selection is for interface coverage, not representativeness or diagnostic difficulty.

The derived bundle is `outputs/synthea-fhir-r4/v0.1/encounter-001/bundle.json`.
Its ten resources are one each of Patient, Encounter, Condition, Observation,
MedicationRequest, DocumentReference, DiagnosticReport, Practitioner, Organization
and Location. The observation is body temperature; this pilot does not establish
microbiology or medication-administration coverage. Supporting resources were
resolved from the explicitly supplied Synthea provider/hospital bundles.

This is a **retrospective encounter slice of export-time chart state**, not an
as-of reconstruction at encounter end. Source condition resolution/abatement,
completed prescriptions, patient attributes and embedded note history remain as
exported. There is no temporal cutoff or clinical-time progression. The default
task is a retrospective summary; diagnoses are already visible. Do not score this
as blinded diagnosis or claim future-information isolation. The note and structured
records can contain different levels of detail; missing records were not filled in.

`clinical_sim.synthea` preserves source bytes and records input hashes. It selects
encounter-linked clinical resources plus the patient and referenced support
resources, and rejects unresolved references or dependencies on another encounter's
clinical resources. It resolves UUID and unique identifier-based references to
`ResourceType/id`, changes transaction POST entries to PUT for stable IDs, and
removes export metadata/profile assertions from the derived base-R4 resources.
Every original selected resource and transformation is retained in the private
source ledger. Original input files are not modified or copied into Git.

The shared gateway now exposes a fixed set of patient-scoped search types and
type-specific parameters, including Encounter, Condition, MedicationRequest and
MedicationAdministration. Supporting resources can be read by exact allowlisted
reference; they are not searched with an invented patient parameter. The viewer
renders structured demographics, conditions, encounter dates, coded/component
observations, reports and medications without requiring NEJM section titles.
The source-backed scope statement appears in the UI and initial agent packet.
The action/token budget and absence of KB access are unchanged. The expanded tool
schema is a changed harness condition and should be frozen for future comparisons.

Observed checks:

- Offline base-R4 validation: zero errors/fatal issues, 24 warnings and 11 information
  messages. Warnings include missing narratives/performer, unavailable terminology
  validation, unknown extensions, decimal precision and identifier terminology.
  US Core and full external terminology conformance are not established.
- Ten API reads preserve all submitted fields; the human chart returns exactly
  the ten-resource snapshot and decodes both text attachments.
- A scripted policy exercises the actual agent loop with six real FHIR searches
  and a reserved final response: eight scripted model invocations, zero external
  model calls. Patient/encounter scope and unissued pagination rejections pass.
- All 14 advertised search types have their base parameters checked against the
  running CapabilityStatement. Actual `code:text` searches pass for Condition,
  Observation and DiagnosticReport. Broader clinical coverage remains untested.
- Browser checks cover overview, notes, temperature value/date, prescription and
  the successful connection-check control. The existing NEJM local fake-Responses
  transport/workspace regression also passes.

Reports are in `outputs/synthea-fhir-r4/v0.1/api-check-03/report.json`,
`outputs/synthea-fhir-r4/v0.1/workspace-check.json`, and the encounter's
`validation/outcome.json`. Earlier check directories retain a sandbox-blocked
attempt and an imported run whose report parser failed; `api-check-03` is the
completed read-only rerun. Source, derived charts and run artifacts remain ignored.

To restart this already-imported pilot, run these in separate terminals:

```sh
CLINICAL_FHIR_PORT=8089 CLINICAL_FHIR_INSTANCE=fhir-synthea sh scripts/run_fhir_server.sh
python3 -m clinical_sim.app --port 8091 --bundle outputs/synthea-fhir-r4/v0.1/encounter-001/bundle.json --fhir-base http://127.0.0.1:8089/fhir
```

To repeat the local read-only compatibility test, choose a fresh output directory:

```sh
python3 -m clinical_sim.snapshot_smoke outputs/synthea-fhir-r4/v0.1/encounter-001 outputs/synthea-fhir-r4/NEXT_CHECK --base http://127.0.0.1:8089/fhir
```

`--import-bundle` is setup-only and requires a fresh isolated server. The preparation
CLI accepts an explicit patient bundle, encounter reference and optional `--support`
bundles. Clinical task validation and live model performance remain separate work.

## Full 103-case collection

Converted on 2026-12-03 into `outputs/nejm-fhir-r4/v0.2-all/`. All 103 input files
are represented, with immutable original bytes verified by SHA-256. Each case has
an opaque Patient identity, a transaction `bundle.json`, a provenance manifest,
and separate private projection/reference files. NEJM remains development evaluation.

The collection contains 103 Patients, 721 DocumentReferences, 1,663 Observations,
and 361 DiagnosticReports: **2,848 resources**. The full-view baseline matches the
SEAL-ID adapter and renderer exactly for every case. Only public bundles are eligible
for import; collection manifests and private directories must stay outside candidate access.

Offline HAPI base-R4 validation passed for **103/103 cases, zero errors or fatal issues**.
There are 4,989 warnings: 1,663 each for missing observation performers, missing
effective times, and interpretation text without codes. These reflect the retained
mapping; no dates, performers or terminology codes were invented or warnings suppressed.
Clinical validity and clinical evaluation readiness have not been adjudicated.

Reports in the collection root are `manifest.json`, `validation-summary.json`,
and `baseline-comparison.json`; each case also has `validation/outcome.json`.
The original pilot output is preserved. **The running server and viewer still use
the original single-case pilot; the new collection has not been imported.** Cohort
import and patient selection need to preserve the existing per-case tool boundary.

Repeat conversion into a fresh versioned directory, then validate all bundles in
one JVM (the commands below do not import resources or call a model):

```sh
python3 -m clinical_sim.batch_convert datasets/eval/nejm_eval outputs/nejm-fhir-r4/NEW_VERSION --expected-count 103
java -Xmx2g -cp .runtime/hapi/9.0.0/hapi-fhir-cli.jar scripts/ValidateR4.java --batch outputs/nejm-fhir-r4/NEW_VERSION
```

The converter preflights all cases, rejects duplicate source identities, refuses
existing output, checks source hashes, and publishes only the completed collection.
The validator writes per-case outcomes and exits unsuccessfully if any validation
fails; validation outcomes are never overwritten. The v0.2 aggregate reports and
manifest validation statuses were recorded after inspecting those outcomes and
checking the independent SEAL-ID baseline comparison.

## Original one-case API pilot

Implemented and exercised locally on 2026-12-02. The [clinical workspace](WORKSPACE.md)
added on 2026-12-03 provides a chart viewer and bounded Luna runner on port 8090.
No real model call, grading or clinical adjudication has run yet. KB access remains off.

## What is running

- HAPI FHIR Server 9.0.0, application from official `hapiproject/hapi:v9.0.0-1`.
- FHIR R4 (4.0.1), base URL `http://127.0.0.1:8088/fhir`.
- Java WAR execution on the host, tested with Java 22.0.1; Docker is not required.
- Persistent H2 storage under `.runtime/fhir-server/data/`.
- Listener bound to loopback only. This setup server allows writes and has no
  candidate authentication layer. Do not expose it publicly. The workspace runner
  enforces read-only calls and case scope at its model-tool boundary.

The official CLI's documented `run-server` command is absent from CLI 9.0.0.
The fetch script instead verifies a pinned official image manifest and application
layer, then extracts only `app/main.war`. It does not install a container runtime.
The exact digests and downloaded WAR hash are recorded in
`.runtime/hapi-server/9.0.0-1/download-manifest.json`.

## Converted case and mapping

The first lexicographically selected non-smoke NEJM input was converted through
an explicit single-file loader. Local artifacts are in
`outputs/nejm-fhir-r4/v0.1/case-001/`; its private manifest records source identity,
source/bundle hashes and the opaque Patient reference.

| Resource | Count | Representation |
| --- | ---: | --- |
| Patient | 1 | Opaque identity; demographic details retained in the document |
| DocumentReference | 7 | One document per full-view section; inline UTF-8 text attachments and XHTML narrative |
| Observation | 20 | Lab results, numeric/text values, original units, reference ranges and flags |
| DiagnosticReport | 1 | Imaging report preserved as text |

The section text matches the SEAL-ID full-view renderer exactly for this case,
including supplemental evidence. There is no whole-vignette document. Lab and
imaging documents duplicate their structured views for fidelity; this is one piece
of evidence in two representations, not independent corroboration.

Conversion does not infer dates, performers, birth dates, administrative gender,
LOINC/UCUM codes, encounters, orders or administration events. Result/report status
is `unknown`; `DocumentReference.status=current` describes the generated document
reference, not a final clinical report. Missing age unit defaults to years to match
SEAL-ID, explicitly recorded as a normalization assumption. Known relative
chronology remains in text.

Only allowlisted candidate-visible fields enter `bundle.json`. Gold, source title,
source metadata, management annotations and other private fields are not imported.
The converter keeps a private projection, baseline, reference and resource-to-field
ledger alongside the import bundle. Original dataset bytes and manifests are unchanged.

## Validation and observed checks

HAPI's R4 instance validator with default profile support, common-code terminology
support and in-memory terminology validation produced **0 errors and 60 warnings**:

- 20 missing observation performers: absent in the source.
- 20 missing structured observation times: not fabricated from narrative chronology.
- 20 textual interpretation flags without terminology codes: original flags retained;
  reviewed code mapping is future work.

Validation runs offline, against base R4 rather than US Core or another clinical
implementation guide. This is not a claim of universal interoperability or clinical
validity. The stock CLI validator initially lacked MIME terminology support; the
small Java entry point supplies that support without suppressing validation errors.
A synthetic Observation missing required `status` was correctly rejected.

Local reports:

- `outputs/nejm-fhir-r4/v0.1/case-001/validation/outcome.json`: machine-readable OperationOutcome.
- `outputs/nejm-fhir-r4/v0.1/case-001/validation/review.json`: validator configuration and warning review.
- `outputs/nejm-fhir-r4/v0.1/case-001/api-smoke-02/report.json`: passing API report.
- `outputs/nejm-fhir-r4/v0.1/case-001/api-smoke-02/http/`: private HTTP trace.

The API smoke check completed 40 HTTP requests: capabilities, all 29 resource
reads, searches over four Observation pages/two document pages/one report page,
empty search, missing-resource 404 and strict unsupported-parameter 400.
All submitted fields survived retrieval, allowing equivalent XHTML entity
serialization; decoded document text remained exact. The first import trace is
retained in `api-smoke-01`; its comparison stopped on equivalent XHTML escaping,
which is covered by a regression test in the passing check.

## Repeat locally

Run from the repository root. Downloads contain software only; no case is sent
to an external server. Download scripts verify pinned release digests.

```sh
python3 scripts/fetch_hapi_server.py
python3 scripts/fetch_validator.py
sh scripts/run_fhir_server.sh
```

Keep the server command running in its terminal; Ctrl-C stops it. Restarting uses
the same database. Do not start a second instance on port 8088. The active Codex
session may already be running the server; check metadata first.

```sh
curl -H 'Accept: application/fhir+json' http://127.0.0.1:8088/fhir/metadata
curl -H 'Accept: application/fhir+json' 'http://127.0.0.1:8088/fhir/Patient?_count=1'
```

Use the returned Patient ID in a patient-scoped search:

```sh
curl -H 'Accept: application/fhir+json' 'http://127.0.0.1:8088/fhir/Observation?patient=PATIENT_ID&_count=5'
curl -H 'Accept: application/fhir+json' 'http://127.0.0.1:8088/fhir/DocumentReference?patient=PATIENT_ID'
```

Replace `PATIENT_ID` with the actual opaque ID. Follow the returned Bundle `next`
link for pagination. Read any result at `/fhir/RESOURCE_TYPE/RESOURCE_ID`.
For documents, `text.div` is readable XHTML; `content[].attachment.data` contains
the base64-encoded UTF-8 section text. No external document fetch is needed.

The following reuses the converted case and checks the already-populated server;
choose a fresh output directory on each run:

```sh
python3 -m clinical_sim.api_smoke outputs/nejm-fhir-r4/v0.1/case-001 outputs/api-check-next
```

For a new conversion, use an explicit source file and a new versioned output:

```sh
python3 -m clinical_sim.convert PATH_TO_NEJM_JSON outputs/nejm-fhir-r4/NEW_VERSION/case-001
```

Validate before import (substitute that output path when using a new conversion):

```sh
java -Xmx2g -cp .runtime/hapi/9.0.0/hapi-fhir-cli.jar scripts/ValidateR4.java outputs/nejm-fhir-r4/v0.1/case-001/bundle.json outputs/validation-outcome.json
```

Review warnings and require zero errors. On a fresh isolated server, add
`--import-bundle` to `clinical_sim.api_smoke`; this performs a transaction before
the read checks. It refuses imports if it detects other patients. The default
smoke command is read-only. This guard is not a general authorization mechanism.

Run synthetic regression tests with:

```sh
python3 -m unittest discover -s tests -v
```

Next work: review clinical mapping and run the differential task through the
workspace after entering the API key. A broader terminology mapping and
additional cases follow after the first conversion is clinically reviewed.


## MIMIC demo cohort

All 43 admission +24h snapshots are imported into the isolated `fhir-mimic` HAPI
instance on 8094 and selectable in the viewer on 8093. The collection is
`outputs/mimic-fhir-r4/v0.2/`; all 7,813 resources passed base-R4 validation and
complete API round-trip checks. Relative clinical time uses declared local
extensions, not fabricated absolute dates. For startup, fidelity checks, private
reference boundaries and limitations see [MIMIC EHR demo](MIMIC_POC.md#live-mimic-ehr-demo).
