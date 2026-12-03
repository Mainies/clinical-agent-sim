# What survives from MIMIC into our EHR?

4 December 2026 · Public MIMIC-IV and ED demo 2.2 · 43 selected admissions from 26 patients

**The converter preserved every published time offset. Most information loss happens when building the 24-hour packet.** We verified all 7,693 registered resources against local HAPI. The chart contains 43 Patient records, 43 Encounters and 7,607 clinical rows. Of those rows, 7,108 (93.4%) have both an event clock and a storage clock. The other 499 have only an ED time or proxy. This percentage describes the selected chart contents. It cannot measure coverage of the whole raw record.

[Detailed counts by table and cutoff](MIMIC_TEMPORAL_TABLES.md) · [Audit code](../clinical_sim/temporal_audit.py)

![Coverage and early disclosure at successive cutoffs](diagrams/mimic-temporal-audit.svg)

## Where the clocks went

| Stage | What survives |
| --- | --- |
| Raw | Shifted admission and discharge datetimes, ED and ward movements, event and documentation timestamps, order and schedule clocks. Completeness varies by table. |
| Published packet | Admission becomes hour zero. Strict rows require an event from 0 through +24 hours and a storage time between that event and +24 hours. Selected ED context is separate. The packet drops the absolute admission anchor. Some microbiology source rows retain calendar dates. |
| FHIR R4 | All 7,607 event offsets and all 7,108 supplied storage offsets reconciled to source precision. Local extensions carry observed-hour, available-hour and time-assurance. Encounter carries cutoff-hour. The original packet row remains attached. |
| Standard date queries | None of these charts populated native encounter bounds, clinical effective instants or result issue instants in the inspected fields. Medication effectivePeriod contains an offset extension. Ordinary R4 date filters cannot reconstruct this timeline from these fields. HAPI update times describe import activity. |
| Browser and agent | The browser rounds offsets for display. The agent can read the extensions. Both currently see a fixed published snapshot. Asking a question about an earlier hour does not enforce an earlier evidence boundary. |

The clocks mean different things. In [labs](https://mimic.mit.edu/docs/iv/modules/hosp/labevents.html), storage approximates release in the lab system. In [ICU charting](https://mimic.mit.edu/docs/iv/modules/icu/chartevents.html) it reflects entry or validation. In [eMAR](https://mimic.mit.edu/docs/iv/modules/hosp/emar.html) it reflects documentation, including events where a dose was withheld. In [microbiology](https://mimic.mit.edu/docs/iv/modules/hosp/microbiologyevents.html) it can represent the last update. Earlier versions are unavailable. None proves when a clinician read a result.

## What the first-day filter removed

Counts are rows. One specimen may produce several rows. Each row in the raw denominator has an exact patient and admission match. ICU counts here use the eleven selected vital item codes. Columns after Raw are mutually exclusive.

| Source | Raw | Before admission | Event after +24 h | Missing storage in window | Storage before event in window | Stored after +24 h | Strict FHIR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Labs | 16,576 | 570 | 12,673 | 18 | 0 | 169 | 3,146 |
| ICU vitals | 19,690 | 0 | 16,718 | 0 | 15 | 81 | 2,876 |
| Medication events | 5,463 | 55 | 4,771 | 0 | 11 | 2 | 624 |
| Microbiology | 683 | 0 | 380 | 1 | 0 | 276 | 26 |

Of 7,245 post-admission rows occurring by +24 hours in these streams, 6,672 entered the strict packet. Another 528 had later storage times across 38 admissions. The remaining 45 had missing or reversed clocks. Keep those uncertainties explicit. A later result alone cannot establish that its order was visible earlier.

Median event-to-storage delays among retained rows were 61 minutes for labs, 22 for ICU vitals, 1 for eMAR and 262.5 for microbiology. The respective 90th percentiles were 150, 91, 16 and 836 minutes. These estimates exclude delayed records beyond the cutoff. They underrepresent long delays.

All paired offsets fell on minute boundaries. Within admissions, 6,607 rows shared a storage timestamp with another row, in 916 groups. Reveal ties together. Sorting by resource ID can stabilise display order without implying a clinical sequence.

## Why admission looks sparse

The ED visit began a median of 4 hours 16 minutes before hospital admission in 34 linked stays. All 34 ED exits occurred after admission. The original linkage procedure requires an eventual ED exit by +24 hours. Reusing that decision at hour zero relies on hindsight.

- Of 570 directly linked pre-admission labs, 543 had ordered clocks by +24 hours. The ED extractor kept 436 numeric rows and excluded 107 others. The other 27 lacked usable paired timing. At admission itself 431 retained results were already stored, across only 10 admissions.
- Another 1,257 lab rows had no admission ID, matched the same patient during the linked ED interval and had storage by admission. These span 29 admissions. Combining all directly linked results and these candidates would yield 1,795 rows across 34 admissions at hour zero. This is a sensitivity analysis. No inferred link was published or adjudicated.
- The 499 weaker rows comprise 34 triage rows using arrival as a proxy, 138 ED vital rows and 327 medication history rows using chart time. The latter came from 377 rows after collapsing identical time/name combinations. None has independent storage time. Do not silently promote these to confirmed availability.

## What an earlier or later consultation could see

Filtering the **existing published rows** by storage time gives the following upper-level coverage. This is a retrospective calculation. It does not reproduce historical screen contents. The 499 weaker rows are outside these counts.

| Cutoff | Paired rows stored | Admissions with any | Rows revealed too early by event time alone |
| --- | ---: | ---: | ---: |
| Admission | 431 | 10 | 5 |
| +6 h | 2,390 | 35 | 267 |
| +12 h | 4,192 | 39 | 273 |
| +24 h | 7,108 | 43 | 0 |

The figure's lower panel instead starts from the four raw post-admission streams. That includes results stored after the published cutoff. This explains why the figure shows 404 premature rows at +6 hours versus 267 in the frozen chart.

Later consultations require rebuilding from raw data. Applying the original survival and stay rules at each later cutoff leaves 38 admissions at +48 hours and 36 at +72. Across those respective groups the four post-admission streams contain 11,509 and 15,166 cumulative paired rows, including 5,074 and 3,925 newly stored in the preceding day. All remaining admissions gain evidence. Compare the same eligible admissions across time when measuring change.

## Other available clocks

The raw first day includes 2,780 order rows, 1,193 pharmacy entries, 1,380 prescription starts, 60 transfer starts and 20 ICU stay starts. The current extraction omits those streams and the eMAR schedule clock. Another 20,787 ICU chart rows fall outside the chosen vital codes. These counts overlap clinically. An order, a planned start, an administration event and its documentation answer different questions. Later stop times, final statuses and discharge fields can leak future information if imported wholesale.

## Implications for the harness

Keep the consultation fixed to one published snapshot. A future publisher can build different cutoffs behind the same interface. Apply visibility before counts, summaries, reads, pagination and citations. Preserve both clocks and their meanings. A missing availability clock needs an explicit policy. Keep ambiguous matches private. Never use model runtime to advance a patient timeline.

If we later compare cutoffs, start with +6, +12 and +24 hours. Keep the same 35 admissions with paired evidence by +6 for a coverage-matched comparison and report the other eight separately. Coverage is a feasibility measure. It does not establish answerability. Defer admission-time evaluation until ED linkage is reviewed.

## Reproduction and limits

The audit reads checksummed compressed CSV inputs and replays the pinned demo screening and ED extraction helpers. It matches each published packet to the unified EHR by hash, checks every source pointer and embedded row, and compares timing multisets against the raw extraction. Labs and microbiology use event IDs. Where IDs were omitted, matching uses admission, times and selected source fields with multiplicity. Ten excess medication rows share a match key, so individual raw identity is ambiguous there. The optional live check reads each chart through the scoped gateway and compares extensions.

The cohort was selected retrospectively by first-listed infection and survival through +24 hours. Repeated admissions are clustered by patient. The audit excludes unlinked rows except for the explicit ED sensitivity analysis. It cannot establish historical chart versions, clinical correctness or generalizability to full MIMIC.

From the simulator root, set WORKBENCH to the trusted local demo workbench. Its environment supplies DuckDB and pandas. Use a fresh output path for each run. Omit the FHIR flag for a files-only comparison.

```sh
"$WORKBENCH/.venv/bin/python" -B -m clinical_sim.temporal_audit \
  --workbench "$WORKBENCH" --fhir-base http://127.0.0.1:8088/fhir \
  --output outputs/temporal-audit/recheck/aggregate.json
python3 scripts/render_temporal_audit.py outputs/temporal-audit/recheck/aggregate.json docs
```

The original aggregate is local under outputs/temporal-audit/v2. Only aggregate tables and the figure belong in public documentation. No chart, source file or candidate prompt changed during the audit.
