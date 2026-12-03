# Next design discussion

The [harness probe work list](HARNESS_PROBE.md) tracks reproduced limitations,
acceptance checks and the recommended development charts. Start with H1–H5.


**Current priority is harness stability.** Keep one question, one scoped snapshot and
one serial loop. Use the [event contract](HARNESS_EVENTS.md) and repeatable fixtures
to check what each request contained, why a read failed, and what ended the run.
The next review should compare a successful retrieval, a withheld result and a
failed provider call using the same synthetic chart.

The first local model candidate is [MedGemma 2 on the GB10](MEDGEMMA_2_GB10.md),
tracked as H15. Keep model-specific formatting in the provider adapter and
preserve the same serial controller for comparative runs.

## Deferred chart and research decisions

Use [MIMIC as the temporal baseline](MIMIC_TEMPORAL_AUDIT.md). Before changing the
publisher, decide whether unassigned ED labs can ever be linked and how to show
events with uncertain availability. Keep NEJM for presentation-based reasoning
and Synthea for interface checks. Defer the AMR plugin and clinical workflows.

| Order | Decision | Recommendation and evidence needed |
| --- | --- | --- |
| 1 | How tightly should we profile R4? | Start with local constraints on identity, subject, scope, provenance, units, missingness and availability. Decide whether a published implementation guide is needed for another site. Add an analytical CDM only for a demonstrated requirement. |
| 2 | When does a medication row establish administration? | Review source event labels and exceptions with a clinician. Compare explicit R4 status and statusReason mappings against leaving ambiguous rows unknown. Require examples of withheld, partial and corrected doses before remapping. |
| 3 | How should microbiology and terminology align? | Compare the current flat records with linked Specimen, DiagnosticReport and Observation records. Require source-supported links, result versions and release times. Review local-to-standard code and unit mappings independently. Preserve unmatched originals. |
| 4 | What should appear on chart open? | Try patient details, source documentation and a clear availability boundary on one chart per source. Identify missing fields that affect ordinary work. Keep the patient list unified. Decide how to distinguish absent documentation from absent findings. |
| 5 | What does the model see first? | Compare the existing minimal prompt with resource counts enabled, holding the chart, policy and budget fixed. Measure time to relevant evidence, missed evidence and unsupported claims. Decide whether any presenting statement needs a verifiable source citation. |
| 6 | How should retrieval spend context? | Compare compact and raw with the **same context strategy**. Record provider usage, withheld pages and evidence fidelity. Consider a provider tokenizer, smaller pages, explicit ordering and narrower filters before transcript eviction. Decide whether to reserve time for final synthesis or require a read before answering. |
| 7 | Which access model is needed? | Keep the demo local and single-user. Before sharing, define identity, patient grants, session isolation, credential handling, audit retention, approved endpoints and export rules. MCP alone supplies no user authorization. |
| 8 | How should we evaluate one human question? | Choose a task and snapshot first. Separate evidence retrieval, reasoning, uncertainty and usefulness to the clinician. Keep private retrospective references separate. Compare clinician alone, assistant alone and clinician with assistance if measuring human benefit. Log infrastructure failures separately. |

## Later, after the chart decisions

- **Clinical tools and skills.** Decide which repeated queries deserve a deterministic tool. A stewardship review could collect medications, allergies and available microbiology. Decide whether indication comes from the clinician or a cited chart finding. Missing data must remain explicit. Start with one instruction skill and one scoped read per action. Only consider subloops or batches after measuring failures, with shared limits and attribution.
- **Knowledge.** Keep retrieval disabled until approved sources, release dates, licensing, search scope and citation rules are settled. Separate general guidance from patient evidence in answers and traces.
- **Full MIMIC.** After agreeing on mappings and access controls, package a site-run extractor with a versioned cohort definition, deterministic cutoff rules, mapping checks, manifest, quarantine report and repeatable import. Test on synthetic fixtures and the demo first. Decide local inference, network restrictions and permitted aggregate exports with the site. No full dataset transfer or remote deployment is assumed.
- **Orchestration.** Defer parallel tools, additional agents and workflow execution. If introduced, specify per-attempt charging, ordering, timeout and partial failure semantics before comparing policies.

Record approved changes alongside the [current decisions](CONSULTATION_ENGINE.md). Preserve a runnable comparison profile for any experiment.
