# The shared chart contract

See the [current clinical data contract](CLINICAL_DATA_CONTRACT.md), the [MIMIC temporal audit](MIMIC_TEMPORAL_AUDIT.md) and the
[consultation event contract](HARNESS_EVENTS.md) for the current evidence and execution boundaries.


**Decision 01. Use FHIR R4 as the common clinical model for this pilot.** HAPI serves the records. The source bundles and manifests pin which records belong to a consultation. A separate analytical database would need a specific query or portability requirement to justify maintaining a second mapping.

Base R4 provides structure. The local conventions below determine what an observation, time or medication actually means across these imports. This is a description of current mappings. Formal profiles, terminology bindings and conformance tests remain open.

| Area | Current representation | Interpretation and limits |
| --- | --- | --- |
| Identity | Patient, resource IDs, subject or patient references, Encounter where supplied | Registration labels are display aliases. MIMIC admissions stay isolated even for the same person. A missing Encounter carries no implied admission. |
| NEJM | 103 development evaluation charts. Prepared case fields become Observation panels, components and laboratory values. Demographics live on Patient. | Preserve the supplied field text. A panel is neither an authored note nor a verified transcript of the article. No inferred dates, outcomes or new clinical documentation. |
| MIMIC demo | 43 frozen admission snapshots from 26 people. ED fields, labs, vital signs and microbiology use Observation. Medication history and administration rows use separate types. | The evidence boundary is the first 24 hours under the source packet rules. Documentation time can be uncertain. Later private retrospective material stays outside the chart. |
| Synthea | One synthetic encounter slice with linked supporting resources, including original documentation | Retain source references and codes. Synthetic source documents are distinct from text authored during conversion. |
| Values | Observation.code, value[x], component, interpretation, referenceRange, dataAbsentReason | Preserve comparators, units, source flags and text. Missing, negative, pending and unknown have different meanings. No automatic unit conversion or inference from a missing row. |
| Time | Native effective[x], issued and encounter periods where present. Local observed-hour, available-hour, cutoff-hour and time-assurance extensions where supplied | Relative hours use admission as zero. Event time can precede availability. Never turn relative hours into invented calendar dates. Server update time is operational metadata. |
| Medicines | MedicationStatement, MedicationRequest and MedicationAdministration | History, order and administration are distinct. The previous mapping audit found 624 unknown administration statuses including 54 source rows marked Not Given. Review the source row before asserting a dose was received. Mapping changes require review. |
| Microbiology | Some results are flattened Observations with source fields | The previous audit identified 26 flattened records. Specimen, organism, susceptibility and release relationships need review before automated interpretation. |
| Terminology | Original coding where supplied, local section and item codes, text-only labels | Most observations use local codes. Identical labels alone cannot establish equivalence. Preserve original coding when adding reviewed mappings. |
| Provenance | Source pointer and source row extensions where present, original bundle digest and conversion manifest, host registration ledger | Extensions live under the local clinical-agent-sim.invalid namespace. They preserve qualifiers the standard fields may omit. The private ledger and scoring references stay outside candidate access. |

The registered set has 147 charts and 11,743 resources. No mappings or bundles changed in this refactor. Base validation and successful HTTP reads establish structural properties only.

## Publication boundary

The host checks the selected bundle digest against the cohort and available manifest. The caller supplies a trusted **public** bundle. The loader cannot redact a mistakenly published diagnosis. The gateway scopes searches, validates returned resources against that snapshot and tracks pagination per question. Only allowlisted scope metadata is passed to the candidate. Human chart browsing and model retrieval are separate reads.

Compact search is a display projection. Resource reads and local audits retain the returned FHIR. The preview under Source record uses the pinned snapshot, so server-added version metadata can differ. Cite the actual retrieved version when available.

Changes to clinical meaning need a new versioned conversion output, a field-level comparison against source evidence and an explicit decision on affected evaluations. Keep sibling variants together and NEJM out of training.
