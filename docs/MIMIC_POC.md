# MIMIC infectious-disease proof of concept

[Build a local MIMIC cohort and reusable EHR questions without a model](MIMIC_PIPELINE.md).

See the [MIMIC temporal audit](MIMIC_TEMPORAL_AUDIT.md) and the
[consultation event contract](HARNESS_EVENTS.md) for the current evidence and execution boundaries.


Current EHR: all 43 admission snapshots are consolidated with NEJM and Synthea
at **http://127.0.0.1:8090**, using the common FHIR endpoint on 8088 and the same
clinical sections. The original standalone setup described below is retained
for provenance. Source evidence and admission boundaries are unchanged.


Updated 2026-12-03. Scope agreed with the user: first-listed infection admissions,
a fixed admission +24-hour chart, and private retrospective review of investigations
when that chart may not support a specific diagnosis. Keep the existing demo as a
proof of concept; do not expand into credentialed datasets or simulated new tests.

## Current result

The reproducible rule-based screen selects **43 admissions from 26 patients** in
the public MIMIC-IV 2.2 demo. All survive and remain admitted at the 24-hour
landmark. This is a selected survivor/length-of-stay population, not all infection
presentations. A first-listed retrospective infection code is a screening proxy,
not an adjudicated principal diagnosis or evidence of what was diagnosable at 24h.

The earlier count of 22 was limited to the ICD infectious-disease chapter. The
explicit infection rulebook also includes site-specific and complication codes.
It excludes context-only, symptom-only and mimic-only matches from selection.

| First-listed rule group | Admissions |
| --- | ---: |
| Sepsis | 15 |
| Postprocedure infection | 6 |
| Influenza/pneumonia | 4 |
| Hepatic abscess/portal pyemia | 3 |
| C. difficile | 2 |
| CNS abscess | 2 |
| Intestinal infection | 2 |
| Skin/soft-tissue infection | 2 |
| Viral hepatitis | 2 |
| Other groups combined | 5 |

### Available evidence

These are coverage counts, not counts of clinically informative findings.

| Field | Admissions with at least one row |
| --- | ---: |
| Recorded-by-24h inpatient labs, numeric or text | 43 |
| ED chief complaint, weaker timing assurance | 34 |
| Recorded-by-24h ICU vitals | 19 |
| Recorded-by-24h microbiology result rows | 21 |
| Recorded-by-24h medication event rows | 18 |
| Microbiology sampled by 24h, reported later | 36 |
| Microbiology sampled after 24h | 32 |
| Labs sampled by 24h, reported later | 12 |
| Order records somewhere in admission | 42 |
| Retrospective coded procedures | 34 |

Strict visible totals: 3,146 lab rows, 2,876 ICU vital rows, 26 microbiology rows.
ED context stays separate. Missing medication events do not mean no treatment;
absence of recorded ICU vitals does not mean vital signs were not measured.

## Artifacts and interface

Latest local output: `outputs/mimic-id-screen/v0.2/` (Git ignored).

- `review.private.html`: reviewer overview with coverage filters and case panels.
- `case-NNN/visible.json`: fixed evidence packet, no discharge labels or future results.
- `case-NNN/private/reference.json`: discharge codes, selection explanation and
  patient linkage for review/splitting only.
- `case-NNN/private/trajectory.json` and `.html`: retrospective investigations and
  prescriptions. Prescriptions are recorded care, not proof of administration or
  a standard of correct treatment.
- `manifest.private.json`: rulebook, sources, hashes, patient clusters and call budget.
- `audit.private.json`: temporal/source/pointer checks; all 43 passed, 44 source
  files unchanged. No clinical validation is claimed.

The reviewer page runs at **http://127.0.0.1:8092** while the local server is active:

```sh
python3 scripts/serve_mimic_review.py outputs/mimic-id-screen/v0.2 --port 8092
```

This separate reviewer page contains private hindsight. It is not an EHR candidate
endpoint and must never be supplied to the agent. Its server has an explicit file
allowlist, no model connection or mutation routes, and listens only on localhost.
This is a trusted local development setup, not process isolation for untrusted
candidate code. The existing NEJM/Synthea EHR servers are unchanged.

**All 43 cases are now imported into the separate MIMIC FHIR/EHR demo**, described
below. Both earlier Luna review stages are logged. Clinical grading remains
unimplemented; review failures do not count as evidence of clinical insufficiency.

## Time and provenance rules

For strict inpatient results, require `0 <= observed_hour <= available_hour <= 24`.
`storetime` is only an availability proxy; this export does not contain historical
versions sufficient to prove exactly what the chart showed at every instant.
Keep text lab values and comments as well as numeric values. Do not infer interim
microbiology negativity or a known collection/order from a later result row.

The private timeline partitions lab/microbiology rows into:

1. Collected by 24h, reported later.
2. Collected after 24h.
3. Before admission (not silently merged into strict inpatient evidence).
4. Missing/inconsistent timing, retained for review but not treated as available.

Order time is separate from collection time. Orders do not establish performance;
their exported status can reflect later changes. ICD-coded procedures are dated,
retrospective records without exact availability timestamps. A later finding can
concern a new complication rather than the original diagnostic question. The
dataset cannot by itself prove which result caused a clinician to reach a diagnosis.

The local core/ED demo lacks full clinical notes and radiology/pathology report
narratives. No such findings are reconstructed from orders or discharge codes.
Source files and the original workbench are untouched. Repeated admissions retain
one private patient cluster and must remain together in any future split.

## Bounded Luna review — completed with review failures

The first attempt was blocked before any API calls pending explicit approval. The user
subsequently authorized both reviews and logging. The approved run made **86 attempted
requests**, with **83 saved responses**. One blind request failed at the API layer and
two blind requests were interrupted when the first batch was stopped for recurring
citation errors; those requests were not retried. Original artifacts are preserved.

Prepared request specification:

- Destination: OpenAI Responses API, `https://api.openai.com/v1/responses`.
- Model: `gpt-6-luna`, API storage disabled (`store: false`).
- At most 86 calls: one blind screen and one private review for each of 43 admissions.
- Two concurrent requests; no automatic retries; at most 400,000 input bytes per
  call, 1,536 blind-output tokens and 3,072 private-output tokens.
- Blind payload: fixed 24h packet plus separately labelled ED context, no private
  diagnosis, selection labels, future results or prior model review.
- Private payload: original visible evidence, blind annotation, discharge-code references, investigation
  timeline and recorded prescription context. Full source timeline stays local;
  model lab input keeps first/last/first flagged per test per timing group, and
  prescriptions keep the first instance per drug/dose/route combination. All
  microbiology, orders and coded procedures are included. Reduction is explicit
  and never selected using the hidden diagnosis.
- Raw requests/responses stay in ignored private outputs. Failure is not a score.

The screen distinguishes a specific diagnostic hypothesis, syndrome-only
reasoning and insufficient evidence. It must not automatically convert missing
reports into a claim that the real patient was undiagnosable. Later-test annotations
must cite source pointers and preserve the distinction between performed tests,
orders, date-only procedure codes and actual findings.

Each private review drafts diagnosis and management criteria based on the
visible evidence, with unscorable elements explicitly listed. Exact drugs, doses,
durations or source-control decisions cannot be required from missing context.
Observed treatment is not clinical gold. These drafts require clinician review
before any scored experiment. Source-pointer validity alone does not validate a claim.

## What we take from MAI-DxO

The original SDBench/MAI-DxO paper grades diagnoses against private case references
using a physician-authored five-point rubric, with scores of at least four counted
as correct. It evaluates diagnostic accuracy and test cost; it does not establish
a management-answer rubric for our MIMIC snapshots. Its generative gatekeeper can
invent case-consistent findings for unreported tests. We do not adopt that component.
We borrow the separation of candidate and evaluator information and the need to
calibrate grading against clinicians. ([Original paper, June 2025](https://arxiv.org/html/2506.22405v1))

## Limits of other demo releases

The [MIMIC-IV demo](https://physionet.org/content/mimic-iv-demo/2.2/README.txt)
explicitly excludes free-text clinical notes. The ED demo is already linked in our
extract. The [FHIR demo](https://physionet.org/content/mimic-iv-fhir-demo/2.1.0/)
reformats core and ED demo data; it does not add the missing report narratives.
The [ECG demo](https://physionet.org/content/mimic-iv-ecg-demo/0.1/) overlaps 92 of
the 100 demo patients but provides waveforms without interpretation reports.
[MIMIC-IV-Note](https://physionet.org/content/mimic-iv-note/2.2/) provides discharge
summaries and radiology reports under credentialed access. No new datasets were
downloaded for this screen.

## Verification and next boundary

Six synthetic screening tests cover cutoff edges, delayed availability, deterministic
timeline reduction, citation failures, explicit row labels, interrupted-stage handling
and blind/private API-payload separation. The earlier overlap separation test also passes.
The cohort audit checks source hashes, all strict result/medication cutoffs,
private timing partitions and reduced-row pointers. These are structural checks.

Next: review provisional rubric content and invalid citations, then select chart-summary
and differential questions for the FHIR proof of concept. Keep the harness/policy
refactor and scored clinical evaluation deferred. Approval for the completed 86 calls
does not imply an unlimited new model-run budget.

## Completed screening results

Open **http://127.0.0.1:8092/capability-review.private.html** while the reviewer
server is active. Detailed results are in `capability-review.private.json`; each
case has a `private/review-log.json`, raw request/response files, validation status,
and rubric drafts where a response is present. Protocol and continuation logs
record the exact prompts, script hashes, input changes and bounded call accounting.

An executed Jupyter version is available locally at
`outputs/mimic-id-screen/v0.2/capability-review.private.ipynb`. It contains aggregate
charts, explicit denominators, a case index and optional per-case chart, hidden
rubric and citation inspectors. Run all cells, then select `CASE_ID` in the case
explorer. Default saved outputs contain aggregate information only. The notebook
loads the local report with a SHA-256 check; it does not load credentials or call
models. Rebuild with `scripts/build_capability_notebook.py REPORT_DIR --execute`
using a Python environment with nbformat, nbclient, ipykernel, pandas and matplotlib.

| Stage | Saved responses | Structure and citation pointers pass | Flagged |
| --- | ---: | ---: | --- |
| Blind 24h review | 40/43 | 38/43 | 2 citation failures; 3 missing responses |
| Private retrospective review | 43/43 | 31/43 | 12 citation failures |

Both stages pass the mechanical checks in 26 admissions. A pointer resolving is
not proof of clinical correctness. None of these rubrics are clinically validated.

Among the **38 mechanically passing blind reviews**, Luna classified 31 as
syndrome-only and 7 as insufficient for diagnostic assessment; none was classified
as supporting a specific diagnosis. This is a model's feasibility judgment on our
limited extraction, not proof that the actual patients were undiagnosable.
For management it rated 17 limited and 21 insufficient. **The prompt permitted
only those two management categories**; this does not establish that a fully
supported category was tested and failed.

Among the **31 mechanically passing private reviews**, coded-reference support at
24h was rated partial in 27 and not established in 4. Twenty-nine were recommended
for differential-question review, one for summary only and one as insufficient
context. Later-evidence annotations cited early samples reported late in 25,
later samples in 21, date-only procedures in 10 and order-only evidence in 12
(nonexclusive categories). These interpretations remain unreviewed.

### Execution issues and audit trail

The initial batch was stopped after 29 attempted requests because the model was
inventing or misnesting JSON pointers. Saved outputs were preserved. Only previously
unattempted stages were continued, with explicit pointer labels attached to source
rows and no changes to clinical values. One large packet was completed by shortening
only the generated label key, bringing it below the original 400,000-byte cap.
The overall total remained 86; no attempted request was retried.

The final citation audit found 699 resolving and 75 invalid cited pointers. Invalid
citations remain visible and are excluded from the mechanically passing aggregates.
Input presentation changed during this proof of concept, so its counts should not
be treated as a controlled comparison of model configurations.

Recorded usage from saved responses: 2,548,019 input tokens and 80,007 output tokens
(2,628,026 total). This accounting is incomplete for the three requests without
saved responses; it is not an exact billing total. API storage was disabled for all
86 logged requests. All 43 blind request packets match the fixed visible evidence
after removing added pointer labels. All 44 source-file hashes and temporal checks
still pass.

### Capability judgment

The available charts support a useful engineering proof of concept for retrieval,
factual chart summary and evidence-linked syndrome/differential reasoning. Management
questions should emphasize supported priorities, missing-information checks and
conditional reasoning. Exact-diagnosis accuracy and definitive treatment correctness
need richer evidence and clinician-adjudicated references. Missing medication,
allergy, history, examination and report context cannot be supplied by the hidden
label or inferred from recorded treatment.

This is **task support from the available EHR**, not a score for the FHIR agent's
capability. These screening judgments used extracted JSON directly, not the FHIR
agent. The later EHR integration checks below establish interface operation;
clinical grading and independent human adjudication remain outstanding.


## Live MIMIC EHR demo

Implemented 2026-12-03. Open **http://127.0.0.1:8093** while running. The public
catalog is `outputs/mimic-fhir-r4/v0.3.1-original-data/cohort.json`; its 43 bundles
contain 43 Patient, 43 Encounter, 6,656 Observation, 327 MedicationStatement and
624 MedicationAdministration resources (7,693 total). There are no generated
DocumentReference, Composition or DiagnosticReport resources. Original inputs
are unchanged. ED rows are structured data, not clinician-authored notes.

Only `visible.json` clinical content is converted. Private diagnoses, future-test
timelines, review judgments and rubrics are not imported, served to the candidate,
or injected into its prompt. The converter uses the cohort manifest only for
source hashes, enumeration and private patient linkage. Each admission has its own
surrogate Patient identity to prevent patient searches mixing admissions. These
represent **26 source patients**, not 43 independent people; use the private
patient-cluster linkage for future splits and statistical analyses.

The published chart preserves admission-relative observed and recorded hours in
local FHIR extensions. It does not invent calendar dates, encounter completion,
observation finality, medication administration status or dose. The original eMAR
event text remains visible (including “Not Given”); status is unknown where the
packet does not supply a mapped FHIR status. ED data explicitly retains its weaker
timing assurance. Lab comparators and qualitative values take precedence over a
numeric surrogate, with the full original row preserved in a provenance extension.
Units and source item codes remain source-specific rather than guessed LOINC/UCUM.

This is base FHIR R4, **not US Core or MIMIC implementation-guide conformance**.
Standard calendar-date FHIR searches cannot filter these relative-time extensions.
Read the extensions rather than interpreting an empty date-filtered search as an
absence of results. Missing data stays unknown. Published chart hashes are checked
on loading and source resource fields are checked on every gateway read.

### Run locally

In separate terminals from the repository:

```sh
CLINICAL_FHIR_PORT=8095 CLINICAL_FHIR_INSTANCE=fhir-mimic-original sh scripts/run_fhir_server.sh
```

```sh
.venv/bin/python -m clinical_sim.app --port 8093 \
  --cohort outputs/mimic-fhir-r4/v0.3.1-original-data/cohort.json \
  --fhir-base http://127.0.0.1:8095/fhir \
  --runs runs/mimic-original-data --env-file .env
```

The existing local database is already populated. `--env-file` reads only
`OPENAI_API_KEY` into memory and does not start a model call. The key can also be
entered in the local page. Select an admission, inspect the chart, open **Ask
assistant**, choose a question and click **Run question**. The connection-check
button exercises local FHIR without a model call.

The one-question runner allows up to eight retrieval actions, lean intermediate
output and a 1,024-token final answer; no tests are ordered and no clinical time
advances. KB access remains off. Each run pins the selected bundle and logs its
hash, case ID, question, model exchanges, FHIR tool results and resource versions.
Case switching is blocked during a run, stale-case starts are rejected, and the
viewer clears prior-case answers on switching. This is one shared local workspace,
not a multi-user session service or sandbox for arbitrary candidate code.

### Verification and limits

Current v0.3.1-original-data checks: all 43 bundles passed base-R4 validation
with zero errors (28,971 warnings and 38,332 informational messages). All 7,650
source rows were accounted for exactly once and round-tripped unchanged through
HAPI on port 8095. All charts passed complete resource/identity checks and two
cross-admission rejection checks each. No model calls were made. Report:
`outputs/mimic-fhir-r4/v0.3.1-original-data/roundtrip-check/report.json`.
Regression suite: 61 Python and 24 JavaScript tests passed.

Previous v0.2 verification (retained for historical runs):

- All 43 bundles passed offline base-R4 validation with zero errors. There are
  27,441 warnings and 38,332 informational messages; validation is not warning-free.
  Warnings include missing generated resource narratives, absent performers and
  standard effective dates, local/unvalidated source codes, and some whitespace.
  Unknown source fields were not fabricated to silence recommendations.
- All 43 complete charts round-tripped through HAPI. All 7,650 projected source
  rows matched their source exactly; cross-admission reads and searches were rejected
  for every case. Report: `outputs/mimic-fhir-r4/v0.2/roundtrip-check/report.json`.
- Case 018 also passed individual resource reads and a scripted agent loop over
  five populated resource types, including MedicationAdministration. The scripted
  check made no external model calls. Report: `outputs/mimic-fhir-r4/v0.2/harness-check/report.json`.
- Regression verification: 50 Python tests and 11 JavaScript display tests passed.
  New synthetic tests cover cutoff boundaries, text comparators, zero bounds,
  negative ED timing, private-field exclusion, hash/path failures, pinned runs,
  stale selection and admission isolation.
- Browser verification covered chart loading, the 43-case selector, an actual
  connection check, and clearing the prior answer when changing admissions.
  A live Luna session run on case 018 also completed with eight retrieval actions;
  this is an ungraded demonstration, not a validated clinical result.

The first import check stopped while writing its audit file after importing all
43 bundles. No reimport was needed: the corrected checker completed a separate
read-only full-cohort pass. Import traces and both checks are retained locally.

To reproduce conversion use a fresh versioned output directory with
`python3 -m clinical_sim.mimic SOURCE OUTPUT`, validate with `scripts/ValidateR4.java`,
and use `python3 -m clinical_sim.mimic_smoke OUTPUT NEW_CHECK_DIR --base FHIR_URL`.
The optional `--import-bundles` requires an empty dedicated local server. Source
row ledgers and HTTP traces stay in ignored private local artifacts.

Clinical reference adjudication, automatic grading, broader terminology mapping,
relative-time search support and retrieval-budget tuning remain future work.
The review notebook describes the earlier JSON screen; it is not a scorecard for
these new FHIR agent runs.
