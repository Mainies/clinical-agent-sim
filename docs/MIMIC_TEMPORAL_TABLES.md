# MIMIC timing audit tables

Generated from aggregate counts. See the [audit report](MIMIC_TEMPORAL_AUDIT.md) for definitions and interpretation.

## Raw tables linked to the selected admissions

| Table | Rows | Admissions | Populated clocks |
| --- | ---: | ---: | ---: |
| ed.diagnosis | 87 | 34 | None |
| ed.edstays | 34 | 34 | intime 34, outtime 34 |
| ed.medrecon | 377 | 28 | charttime 377 |
| ed.pyxis | 208 | 33 | charttime 208 |
| ed.triage | 34 | 34 | None |
| ed.vitalsign | 146 | 32 | charttime 146 |
| hosp.admissions | 43 | 43 | admittime 43, dischtime 43, deathtime 2, edregtime 34, edouttime 34 |
| hosp.diagnoses_icd | 796 | 43 | None |
| hosp.drgcodes | 84 | 42 | None |
| hosp.emar | 5,463 | 22 | charttime 5,463, scheduletime 5,463, storetime 5,463 |
| hosp.hcpcsevents | 1 | 1 | chartdate 1 |
| hosp.labevents | 16,576 | 43 | charttime 16,576, storetime 16,479 |
| hosp.microbiologyevents | 683 | 41 | chartdate 683, charttime 683, storedate 677, storetime 677 |
| hosp.pharmacy | 2,940 | 42 | starttime 2,940, stoptime 2,905, entertime 2,940, verifiedtime 2,940, expirationdate 0 |
| hosp.poe | 9,431 | 42 | ordertime 9,431 |
| hosp.prescriptions | 3,549 | 42 | starttime 3,549, stoptime 3,549 |
| hosp.procedures_icd | 137 | 34 | chartdate 137 |
| hosp.services | 53 | 43 | transfertime 53 |
| hosp.transfers | 191 | 43 | intime 191, outtime 148 |
| icu.chartevents | 152,718 | 24 | charttime 152,718, storetime 152,442 |
| icu.datetimeevents | 3,038 | 24 | charttime 3,038, storetime 3,038 |
| icu.icustays | 29 | 24 | intime 29, outtime 29 |
| icu.ingredientevents | 5,704 | 24 | starttime 5,704, endtime 5,704, storetime 5,704 |
| icu.inputevents | 4,575 | 24 | starttime 4,575, endtime 4,575, storetime 4,575 |
| icu.outputevents | 2,212 | 24 | charttime 2,212, storetime 2,212 |
| icu.procedureevents | 266 | 24 | starttime 266, endtime 266, storetime 266 |

Hospital and ICU rows require matching patient and admission IDs. ED child tables use the linked ED stay. Patient-only tables are outside this inventory. Clock counts describe populated columns across linked rows before time filters.

## Other first-day timestamps

| Table | Clock | Rows | Admissions |
| --- | ---: | ---: | ---: |
| hosp.poe | ordertime | 2,780 | 42 |
| hosp.prescriptions | starttime | 1,380 | 42 |
| hosp.pharmacy | entertime | 1,193 | 42 |
| hosp.transfers | intime | 60 | 43 |
| hosp.services | transfertime | 46 | 42 |
| icu.icustays | intime | 20 | 20 |
| icu.inputevents | starttime | 1,017 | 20 |
| icu.outputevents | charttime | 268 | 19 |
| icu.procedureevents | starttime | 102 | 19 |
| icu.chartevents | charttime | 20,787 | 20 |
| icu.datetimeevents | charttime | 381 | 19 |
| icu.ingredientevents | starttime | 1,264 | 19 |
| hosp.emar | scheduletime | 637 | 18 |

The ICU chart events row excludes the selected vital item codes. The medication schedule count can overlap represented medication events. A timestamp alone does not establish availability of every field.

## Current FHIR rows by source section

| Section | Rows | Admissions |
| --- | ---: | ---: |
| labs | 3,146 | 43 |
| triage | 34 | 34 |
| ed_vitals_charttime_only | 138 | 31 |
| home_medications_charttime_only | 327 | 28 |
| microbiology_results | 26 | 21 |
| medication_events | 624 | 18 |
| icu_vitals | 2,876 | 19 |
| ed_phase_labs_available_by_cutoff | 436 | 10 |

## Current chart filtered retrospectively

| Hour | Paired rows stored | Admissions | Premature rows if filtered by event alone | Affected admissions | ED rows with proxy only by cutoff |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 431 | 10 | 5 | 3 | 433 |
| 6 | 2,390 | 35 | 267 | 29 | 499 |
| 12 | 4,192 | 39 | 273 | 24 | 499 |
| 24 | 7,108 | 43 | 0 | 0 | 499 |

## Raw post-admission rows at hour 0

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 0 | 0 | 0 | 0 |
| ICU vital signs | 0 | 0 | 0 | 0 |
| Medication events | 0 | 0 | 0 | 0 |
| Microbiology | 0 | 0 | 0 | 0 |
| All four | 0 | 0 | 0 | 0 |

## Raw post-admission rows at hour 6

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 1,106 | 27 | 170 | 19 |
| ICU vital signs | 736 | 18 | 85 | 14 |
| Medication events | 107 | 17 | 5 | 3 |
| Microbiology | 6 | 4 | 144 | 28 |
| All four | 1,955 | 34 | 404 | 35 |

## Raw post-admission rows at hour 12

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 1,955 | 37 | 232 | 18 |
| ICU vital signs | 1,482 | 18 | 42 | 7 |
| Medication events | 305 | 18 | 1 | 1 |
| Microbiology | 14 | 12 | 210 | 31 |
| All four | 3,756 | 39 | 485 | 35 |

## Raw post-admission rows at hour 24

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 3,146 | 43 | 169 | 12 |
| ICU vital signs | 2,876 | 19 | 81 | 6 |
| Medication events | 624 | 18 | 2 | 2 |
| Microbiology | 26 | 21 | 276 | 36 |
| All four | 6,672 | 43 | 528 | 38 |

## Raw post-admission rows at hour 48

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 5,239 | 43 | 191 | 13 |
| ICU vital signs | 5,413 | 22 | 55 | 8 |
| Medication events | 1,133 | 18 | 3 | 1 |
| Microbiology | 68 | 33 | 294 | 38 |
| All four | 11,853 | 43 | 543 | 39 |

## Raw post-admission rows at hour 72

| Source | Stored rows | Admissions | Premature rows | Affected admissions |
| --- | ---: | ---: | ---: | ---: |
| Hospital labs | 6,775 | 43 | 90 | 8 |
| ICU vital signs | 7,334 | 22 | 44 | 6 |
| Medication events | 1,632 | 18 | 4 | 3 |
| Microbiology | 117 | 37 | 285 | 35 |
| All four | 15,858 | 43 | 423 | 36 |

These tables keep the original 43 admissions at every hour, including people who have left hospital by later landmarks. Counts require ordered event and storage times. The main report separately restricts later estimates to ongoing admissions.
