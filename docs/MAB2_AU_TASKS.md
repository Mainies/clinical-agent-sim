# Which MedAgentBench v2 tasks survive an AU chart conversion?

A clinician opens one chart. Can an agent recover the same chart fact after we
change the representation? Opening the correct chart removes patient search
from the problem. Report this as a **patient-bound adaptation** with its own
denominator. An unmodified run belongs in the [upstream track](GB10_MAB2.md).

The [task map](../config/mab2-au-tasks.json) records the required source resource
types, possible writes and grader dependencies. Its basis is the released
[original rules](https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/medagentbenchevals/refsol.py)
and [new rules](https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/medagentbenchevals/new_refsol.py)
for the [v2 study](https://doi.org/10.1142/9789819824755_0025).
Each cell below covers 30 tasks. Bold entries are candidates. Other families
require a write simulator, except the identity lookup.

| Family | Original suite | New suite |
|---|---|---|
| 1 | Patient identifier lookup, disclosed by chart selection | Repeat imaging |
| 2 | **Age on the benchmark date** | Anticoagulant reconciliation |
| 3 | Record blood pressure | **Mean heart rate over two windows** |
| 4 | **Latest magnesium** | Catheter removal review |
| 5 | Magnesium replacement | Renal imaging and referral |
| 6 | **Mean glucose** | Thyroid follow-up |
| 7 | **Latest glucose** | QT interval review |
| 8 | Orthopaedic referral | Opioid order review |
| 9 | Potassium follow-up | Influenza immunisation review |
| 10 | Glycated haemoglobin follow-up | COVID immunisation review |

Of 600 tasks, 150 enter the read-only pool. We exclude 30 identity tasks and
420 tasks that can require a write. Selecting only instances where no order is
due would leak the branch to the model. A future write track needs isolated
resettable state and an audit of accepted actions, order contents and no-action
branches. New family 4 also depends on existing service requests that the
released tool menu cannot search directly.

## What the conversion check establishes

The [private loader](../clinical_sim/mab2_au_tasks.py) checks the upstream pin,
task file hashes and family counts. Only instruction and context are prompt
fields. Keep patient bindings, selection metadata, rule descriptions and
computed targets outside candidate requests and chart tools.

For a complete single-patient export, compute the target on both representations.
Preserve original identifiers, local codes alongside any additional codings,
numeric values and units. Adding Australian display conventions must leave the
source calculation reproducible. Do not infer an Australian identifier, change
the source timezone or apply Australian clinical thresholds to these questions.

| Rule | Details that can change the expected result |
|---|---|
| Age | Whole years on 13 November 2023, requiring full date of birth. |
| Magnesium and mean glucose | Local MG and GLU observations from 24 hours before 13 November 2023 at 10.15 UTC onwards. The released rules have **no upper bound**. Flag possible future evidence separately when designing a genuinely time-bounded task. |
| Latest glucose | All returned GLU history. Conflicting values at the latest instant make the result depend on server order. The adapter rejects such ties for either latest-value task. |
| Heart rate | Local HEARTRATE observations in inclusive 6-hour and 12-hour windows ending at the supplied clock. Keep original source metadata. The rule drops updates after midnight UTC at the start of 1 January 2025 and accepts absent update times. Re-import can replace server-managed timestamps. |

One new heart-rate task lacks a usable explicit clock. The released grader
substitutes a default. We reject that case, leaving **at most 149** before chart
checks. Record other failures separately, including ambiguous identity,
incomplete export and unusable timestamps or quantities. Report empty windows
separately when analysing performance. Two empty searches can agree after a
shared extraction error.

Matching calculations test a narrow invariant. They cannot establish search
equivalence, AU Core conformance, Australian clinical validity or agent accuracy.
The released graders inspect traces and query a live server. Their first search
page may differ from a complete export. Compare native results separately and
retain original source metadata for replay.

## Reproducing the rule checks

Run the following with the pinned checkout available locally. The optional test
checks both real inventories and asks the released graders to assess synthetic
answers with a fixture in place of HTTP. No model or patient-level output is needed.

```sh
MAB2_CHECKOUT=/path/to/medagentbenchv2 python -B -m unittest discover -s tests -p test_mab2_au_tasks.py
```

### Verify a private conversion run against the original server

Keep the same isolated source server running and unchanged. Replace the paths
and port with the ones used to build the paired run.

```sh
python -B scripts/mab2_au_grader.py --checkout /path/to/medagentbenchv2 --run /path/to/paired-run --port 18080 --report /path/to/paired-run/private/grader.md
```

The optional report contains private answer values and the native decision for each arm. Choose a fresh path outside any candidate-accessible folder.

The command checks the ledger hash and pinned inventory. It submits **both**
stored targets locally to the released read-only graders, which query the
original server via loopback GET. It prints aggregate counts and exits nonzero
on a disagreement, unresolved target or execution failure. A match includes
valid empty results. Inspect the private ledger to distinguish those. The grader
uses an empty action history. This checks target compatibility without testing
a model, its tool access, or an imported Australian server.

## Reuse

The pinned tree contains an [MIT notice in the nested MedAgentBench directory](https://github.com/ericoericochen/medagentbenchv2/blob/46c93f39bd8679af35790eaaa5dd41bc067024a0/medagentbench_v2/src/MedAgentBench/LICENSE).
Retain that notice for covered copies. We found no repository-wide grant
covering all v2 additions and the separate chart image. Verify terms for each
artifact before redistribution. Keep prompts, charts, private targets and
derived exports local.
