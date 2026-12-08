# Build MIMIC patients for the EHR

Use the [clinical data contract](CLINICAL_DATA_CONTRACT.md) for clock semantics, private quality checks and release identity. The earlier demo stays reproducible. This path reads local tables directly and needs neither the old workbench nor ClinSeek. It makes no LLM calls, writes no synthetic notes and does not publish records during extraction.

From the full checkout, build a transfer ZIP with `python3 scripts/package_mimic.py outputs/mimic-source.zip`. The allowlist includes code, generic prompts, rules and tests. Install dependencies separately. No patient files, keys, model weights or server binaries are bundled.

## Build locally

Work inside the environment authorised for the data. Keep the whole output, temporary storage, HAPI database and traces there. Even the visible chart and questions are private research material. Use the project checkout or the source-only transfer package, Python 3.12 or newer and a fresh output directory. Install the optional reader from an approved package source before moving offline.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock.txt -r requirements-mimic.txt
PY=.venv/bin/python
M=/path/to/mimic-iv
ED=/path/to/mimic-iv-ed/ed
R=outputs/mimic-local/id-v2

# Count eligibility without reading event tables or writing a release.
"$PY" -m clinical_sim.mimic_pipeline --hosp "$M/hosp" --release iv-3.1 \
  --limit-patients 25 --out "$R" --screen-only

# Build that same subset. Omit --icu or --ed if unavailable.
"$PY" -m clinical_sim.mimic_pipeline --hosp "$M/hosp" --release iv-3.1 \
  --icu "$M/icu" --ed "$ED" --limit-patients 25 --out "$R"
```

Replace the example version with the actual source release. The label namespaces snapshot IDs and does not verify a version. The builder hashes the tables. It accepts one file per table, named TABLE.csv.gz, TABLE.csv or TABLE.parquet, with original lower-case columns, lossless code strings and consistent identifiers. No network downloads. Test a small subset before scaling. A limit bounds selected people, not input scanning. Large compressed tables still require a full read and hashing. DuckDB uses two threads, a 2 GB database memory setting and local scratch beneath the output parent. Python memory and output disk requirements depend on cohort size. Build in batches using disjoint patient lists for large studies.

| Module | Tables | Purpose |
|---|---|---|
| hosp | admissions, patients, diagnoses_icd, d_icd_diagnoses | Eligibility, grouping and demographics |
| hosp | labevents, d_labitems, microbiologyevents, emar | Linked results and medication event records |
| icu, optional | chartevents, d_items | Eleven selected vital sign item IDs |
| ed, optional | edstays, triage, vitalsign, medrecon | Linked ED context, including pre-admission results |

## Who enters

- The default matches a single first-listed infection code. The [103 inclusion rules](../config/mimic/infection-v1.json) reproduce the infection-role subset of the earlier local ICD-9/10 screen, including title restrictions, prefix exclusions and ICD-10 sequela handling. This retrospective proxy can select incidental or later infections. It is never a diagnostic answer key.
- Pass `--rules path.json` for a reviewed alternative using the same schema, or `--screen all` to drop the diagnosis filter. The same landmark applies. Require a linked patient, known admission and discharge, discharge at or after +24 h and no recorded death by +24 h.
- Use `--subjects path.txt` and/or `--exclude-subjects path.txt` before sampling. Each file holds one private numeric subject_id per line, without a header. Lists must be disjoint. Preserve the lists privately alongside the release. Exclude reserved people before exploring development data.
- Omit the limit to keep all eligible patients. The limit takes whole people in deterministic hash order, retaining every eligible admission. The funnel counts precede the cap. One chart represents one admission. Group repeated admissions using the private patient key across releases. Reconcile older projects by original subject ID under authorised custody because earlier key formats differ. Never treat demo patients as independent merely because they appear in a larger release.

## What enters the chart

Strict rows require a joint patient and admission match and admission ≤ chart time ≤ storage time ≤ admission +24 h. Neither a collection time alone nor a date-only result qualifies. Storage is an availability proxy. Mutable fields and comments can reflect later edits. This reconstruction cannot prove exactly what a clinician saw. Keep retrospective diagnosis codes, discharge timing and membership outside the visible packet. Do not infer correct management from recorded care.

ED context uses the latest directly linked stay starting by admission and ending by the cutoff. Arrival proxies triage time. ED vitals and history require chart time within that stay. Pre-admission labs need collection since ED arrival and ordered storage by cutoff. These rules retain text results and repeated history records, so supplementary counts may differ from the earlier demo. Omit ED for strict-only work. No discharge summaries, radiology narratives, prescriptions or generated clinical documentation are added.

## What the release contains

| Path under R | Use |
|---|---|
| `cohort.json` | Viewer catalogue with opaque admission handles and pinned bundle hashes |
| `case-*/bundle.json` and `manifest.json` | Admission-isolated R4 transaction and visible scope. Relative clocks use project extensions |
| `manifest.private.json` | Patient linkage, first code, filters, source hashes, exclusions, event timing counts and coverage |
| `case-*/private/` | Selected source packet, row mapping and quality.json for private reconciliation |
| `evaluation/questions.json` | Stable questions about administration and, when ED is included, presentation |
| `evaluation/private/references.json` | Chart-derived evidence anchors, fields and review checks |
| `evaluation/manifest.json` | Development membership and question, reference and snapshot pins |

Only the model-facing question and authorised chart evidence belong in any future candidate request. Retain empty inventories as absence-of-record controls. Stratify them separately when reporting results. The references check retrieval and support human review. They cannot independently detect every source mapping error or grade diagnosis and treatment. No split is automatically designated held out.

## Optional local publication and navigation check

Use the project's pinned HAPI validator and server, with Java installed. If absent, stage them beforehand using `python3 scripts/fetch_validator.py` and `python3 scripts/fetch_hapi_server.py`. Use a dedicated empty instance. A failed multi-chart import can leave a partial server. Start a fresh instance before repeating the import. Do not point this at an existing clinical server.

```sh
java -Xmx2g -cp .runtime/hapi/9.0.0/hapi-fhir-cli.jar scripts/ValidateR4.java --batch "$R"
CLINICAL_FHIR_PORT=8240 CLINICAL_FHIR_INSTANCE=mimic-id-v2 bash scripts/run_fhir_server.sh
```

In another terminal, set PY and R as above. Use fresh report directories. For a different port change MIMIC_FHIR_BASE consistently. Omit `--import-bundles` to recheck an already populated matching instance.

```sh
export MIMIC_FHIR_BASE=http://127.0.0.1:8240/fhir
"$PY" -m clinical_sim.mimic_smoke "$R" "$R/import-check" \
  --base "$MIMIC_FHIR_BASE" --import-bundles
"$PY" -m clinical_sim.view_eval exercise "$R/evaluation" --out "$R/navigation-check"
"$PY" -m clinical_sim.app --port 8241 --fhir-base "$MIMIC_FHIR_BASE" \
  --cohort "$R/cohort.json" --profile config/focused.json
```

Open [the chart-only viewer](http://127.0.0.1:8241/). Use the catalogue entry point above. This viewer disables model and transcription requests for these releases. The project loader also checks adjacent manifests for direct loads. Independent clients of the server can bypass application policy. Keep network isolation and access controls at the authorised site. Private SGLang inference is a separate future decision.

After navigation, [build a private browser review](BENCHMARK_READER.md) to inspect each question, returned evidence, exclusions and tool trace.

## Verification on the public demo

The public 2.2 demo rebuild selected 43 of 275 admissions from 26 people, matching prior patient multiplicities. All 43 bundles passed the local R4 validator without errors and round-tripped through a dedicated HAPI instance. The v2 build reconciled 7,807 projected rows including admission demographics and passed 122 native date-search checks. HAPI reported 37,342 warnings. The largest groups concerned shifted calendar years, local code systems, missing resource narratives and missing observation performers. Preserve source gaps. Review decimal range and whitespace warnings before quantitative use. This is base R4 structural evidence only. All 86 scripted navigation checks passed. Of 43 charts, 34 have triage and 18 have medication events. The other questions test missing information. No model accuracy was measured. Full credentialled data, scale and independent clinical review remain unverified.

Run `.venv/bin/python -m unittest discover -s tests` with DuckDB installed for synthetic boundary, selection, relocation and privacy regressions.
