# What a chart can establish

A clinician and an agent should be able to point to the same evidence in a frozen chart. The importer decides eligibility once. The server stores base FHIR R4 resources. Python projects source-linked clinical fields for the browser and tools. A model can select records and interpret findings in an authorised workspace. It has no role in assigning timestamps, filling gaps or preparing MIMIC charts.

## Time in mimic-local-v2

Use the [build instructions](MIMIC_PIPELINE.md) with a fresh directory. Keep the input release, selected modules and patient lists fixed when comparing runs. Never mix imported versions in one HAPI database.

| Question | Rule |
|---|---|
| What is zero? | The supplied de-identified hospital admission clock, published in Encounter.period.start. The snapshot includes the +24 h boundary. |
| When did it happen? | Publish supported event clocks as Observation.effectiveDateTime or MedicationAdministration.effectiveDateTime. Keep the event status. A medication event may document a dose that was withheld. |
| When might it have been visible? | For strict rows require admission ≤ event ≤ storage ≤ cutoff. Preserve storage separately. It approximates documentation availability. A later edit may survive. Never equate storage with verified release to the clinician, Observation.issued or server meta.lastUpdated. |
| What about ED? | Linked pre-admission labs may have negative hours. Triage uses arrival as a proxy. Medication history chart time cannot establish when a dose was taken. Keep proxy times separate from measured events. |
| What if timing is uncertain? | Reject incomplete or inconsistent clocks where the rule requires them. Date-only values never acquire midnight by default. Keep exclusions private. |

The input clock is unzoned. Keep the supplied wall time and append a fixed +00:00 coordinate for [R4 dateTime](https://hl7.org/fhir/R4/datatypes.html#dateTime). This carries no information about the real timezone. Compare within one patient's shifted calendar. Do not infer cross-patient simultaneity, local daylight-saving transitions or true elapsed time across a clock change. External viewers may localise an offset. Use the original study clock and relative hours to audit comparisons. Preserve native timestamps from other sources. Earlier relative-only MIMIC and narrative NEJM evidence cannot acquire calendar precision from this convention.

For example, a specimen at hour 23 with storage at hour 25 contributes no result to the strict chart. The private report can count a late row. Neither the question nor the chart should reveal its existence.

## Local extensions

The project namespace is `https://clinical-agent-sim.invalid/fhir/StructureDefinition/`. These are project conventions. The validation target is **base R4**. There is no assertion of a published implementation guide, terminology equivalence or clinical validity.

| Suffix | Meaning |
|---|---|
| source-pointer, source-row | Pointer into the selected evidence packet and the projected row. These can contain clinical text. They omit private selection labels. |
| observed-hour, available-hour, cutoff-hour | Decimal hours relative to admission. Interpret alongside time-assurance. |
| time-assurance | Distinguishes documented events, storage proxies and weaker ED context. |
| clock-basis, stored-clock | Identify the de-identified wall clock and preserve storage separately from occurrence. |
| source-unit | Recognised on charts that supply it. Never infer a missing measurement unit. |

A third-party client may ignore extensions. Use a native event search for actual effective times and inspect the annotated chart for proxy-only records. The browser and compact tools share deterministic qualifiers, including source units and prohibitions where supplied. Their layouts, pagination and selected fields can differ. Use the referenced source for complete detail. Keep the original checkout for exact replay of version 1 clinical view and chart review pages.

## Private quality accounting

Each admission has a hashed `private/quality.json`. Inspect it locally before selecting tasks. Missingness is a data-quality check. No random masking is applied.

* The denominator starts after linkage and item selection. ED detail requires a selected stay. Unlinked source records outside these filters cannot be counted as missing patient findings.
* Distinguish unloaded modules, no linked rows, all rows excluded and published rows. ED stay selection has separate linkage counts. Lab counts include qualifying pre-admission ED labs in a separate bucket.
* Null and blank field counts use published rows only. Optional fields may legitimately be empty. A missing unit, absent test and explicit negative result have different meanings.
* Reconcile retained counts, unique pointers, resource references and projected payloads before publication. Preserve repeated identical records. This establishes fidelity to selected fields. It cannot detect every upstream omission or determine whether a clinical question is answerable.

## Release and review

Event IDs incorporate the admission namespace, section, projected row and duplicate occurrence. They survive unrelated row reordering. Changes to a row can change its ID. Use hashes for exact snapshot identity. Keep sibling admissions and variants together by original person when splitting datasets.

The Java validation receipt binds the bundle, outcome and validator hashes. Import checks receipts before writing and compares paginated native date searches with the pinned chart. Older unbound outcomes are identified separately during registration. Registration retains private references to upstream evidence. Archive the original directories. Hashes detect accidental changes and require a trusted manifest.

A restricted member makes the registered workspace chart-only. The local scripted navigator can exercise retrieval. No model or transcription connection is needed. This host policy cannot govern independent clients of a raw FHIR server. Keep the database, exports, traces and keys inside the authorised environment.

For a new source stream, document its linkage, occurrence and availability semantics, mutable fields, coverage denominator and display mapping. Test the cutoff, unknowns, repeated rows, source lookup and server round trip. Review a sample before assigning a clinical task. Keep prescriptions, administrations and historical medication lists distinct when extending coverage. A new dataset version requires its own local checks.
