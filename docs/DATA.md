# Local data inventory

Copied on 2026-12-02 from the canonical SEAL-ID transfer bundle. All copies are
independent files, with original manifests preserved. Every copied file was
verified against the source using SHA-256. The local copy ledger is
`datasets/copy_manifest.json`; it includes source provenance and file hashes.

| Directory | Contents | Intended use |
| --- | --- | --- |
| `datasets/kb/` | 360 clinical umbrellas, sampling annotations and audit references | Scenario construction; a filtered evidence projection could support agent retrieval |
| `datasets/training/case_bank/` | 7,195 accepted generated patients and manifest | Scenario development and future explicitly approved training |
| `datasets/eval/generated_release/` | 720 fixed synthetic evaluation cases and manifest | Separate evaluation membership |
| `datasets/eval/nejm_eval/` | 103 NEJM JSON cases | Case-grounded development evaluation |

The source's explicit inspection command passed before copying: 360 umbrellas,
7,195 training cases and 720 evaluation cases. It reports clinical validation as
false. NEJM was counted and copied separately; it is not validated by that importer.

No teacher targets, saved frontier answers, run outputs, model weights, source
archives or SEAL-ID application code were copied. No existing patient generator
is runnable in this new repository yet. Porting it requires a scoped decision.

The canonical KB uses `sourced-adult-kb-bundle/1.0`. The patient-first encounter
generator discussed in planning expects a separate `clinical-generation-kb/1.0`
export; these are not interchangeable file formats.

Training case-bank rows use `clinical-case-bank/1.0` membership and patient text.
Synthetic evaluation rows include private construction references. NEJM source
records may include final diagnoses and other answer-bearing fields. None of
these source files may be exposed wholesale to candidate agents. The simulator
needs an explicit visible-patient projection and a separate private reference store.

These are not complete longitudinal EHRs. Current chart conversion must preserve
source evidence only: no invented timestamps, orders, test results, treatment
branches or clinical notes. Any future authored simulations require a separate
explicitly approved dataset and must not enter these charts. Structural validity
is not clinical adjudication.

All datasets are Git-ignored. Copying locally does not establish redistribution
rights. Keep the source bundle frozen and write any transformations elsewhere.
