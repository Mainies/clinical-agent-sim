# EHR integrity and display review

Reviewed 2026-12-03. This pass tested the read-only EHR foundation independently
of agent reasoning. Fault injection exposed incomplete-chart acceptance, incorrect
response acceptance and loss of clinically relevant display fields. Those defects
are fixed and covered by regression tests. This is engineering verification of
the snapshot viewer/gateway, not clinical validation or a production EHR claim.

## Confirmed defects and fixes

| Area | Failure reproduced | Result after fix |
| --- | --- | --- |
| Chart completeness | Missing search matches or duplicate records could produce a successful chart. | Full human-chart retrieval must match every snapshot identity exactly once. Duplicate pages and missing resources fail closed. Ordinary filtered searches may still correctly return no matches. |
| Response identity | A read could return a different allowlisted resource. Searches could return the wrong resource type or a single resource instead of a search Bundle. | Read identity, search response shape and search type are checked, including later pages. |
| Snapshot integrity | Duplicate identities silently overwrote one another; caller mutation changed the stored snapshot; a single-Patient bundle could still contain another patient's subject reference. | Duplicate identities and foreign/unresolved patient references are rejected; input resources are copied into the snapshot. |
| Failure meaning | A missing allowlisted read was returned as a normal 404; an error OperationOutcome inside a successful search was ignored; corrupt text attachments raised generic decoding exceptions. | These become explicit infrastructure failures. The chart HTTP endpoint returns 503 without a partial resource list. |
| Medication display | Structured dose, route, timing, PRN and administration details were omitted when free text was absent. | Recorded fields are shown without unit conversion or inferred dosing instructions. Order intent, administration status and status reason remain distinct. |
| Allergy and report display | Allergy verification/criticality/reactions were absent. A report attachment suppressed its separate conclusion. | Allergy qualifiers are shown; report status, conclusion and attachment are retained together. |
| Result display | Result status was hidden; a main value suppressed components; range/unsupported values could be labelled missing. | Status is visible, main values and components coexist, ranges/ratios are formatted, and unsupported populated values point to raw FHIR instead of claiming absence. |
| Citations | New resource types were not linked, while a citation to an old version could open the current resource. | Any matching chart resource type may link; versioned citations link only to the exact loaded version. Unavailable versions remain plain text. |
| Refresh failure | Old patient details, counts and scope information could remain visible after failure. | Refresh clears previous chart context immediately; incomplete refresh leaves a clear unverified state and disables chart-dependent controls. Older overlapping requests cannot overwrite newer responses. |

## Test evidence

- **37 Python tests pass**, including 13 focused integrity tests and two HTTP
  integration tests. The latter exercise pagination and inject missing, duplicated,
  changed, foreign and unavailable records through a synthetic localhost server.
- **10 JavaScript display tests pass** against the same formatting functions used
  by the browser. Before the fixes, nine display cases failed; the existing
  zero/false/comparator preservation case already passed.
- Before the gateway fixes, the initial 11-test integrity suite had nine failed
  assertions and two decoding errors within one test; its positive pagination
  case passed. A further foreign-patient fixture independently reproduced a failure.
  Logs are retained under ignored `outputs/ehr-quality/v0.1/`.
- Browser verification used a temporary 20-resource synthetic fixture with 13
  observations, including a second search page. Verified structured prescription
  and administration details, allergy qualifiers, corrected/preliminary/error
  statuses, parent/component values, amended report conclusions, literal untrusted
  note text and absence of browser console errors. Injecting a missing result,
  then refreshing, produced “Chart not verified” with no stale chart content.
- Real NEJM FHIR + local fake-Responses + workspace HTTP regression passed.
  Real Synthea FHIR read/search/harness regression passed at
  `outputs/synthea-fhir-r4/v0.1/api-check-04/report.json`: ten unchanged resources,
  six scripted retrieval actions, zero external model calls.
- The Synthea viewer on port 8091 was restarted with these fixes and its complete
  chart rechecked. The original NEJM process was left running to preserve its
  session; its backend changes take effect on its next restart. Shared static UI
  changes take effect on refresh.

The synthetic HTTP fixture is intentionally a fault-injection stub, not a FHIR
conformance server. Base-R4 validation and real-server integration remain separate
checks. No dataset sources, derived patient bundles or credentials were changed.

## Repeat the checks

```sh
python3 -m unittest discover -s tests -v
node --test tests/test_chart_display.cjs
python3 scripts/check_workspace.py
```

The Python suite's HTTP tests need permission to bind loopback ports.
`check_workspace.py` additionally needs the original NEJM HAPI server on 8088;
it uses a local fake model and never calls OpenAI. For browser reproduction:

```sh
python3 tests/test_ehr_http.py --serve
```

Open the printed fixture viewer URL. The separate printed fixture-control URL
accepts POST JSON with `mode` set to `normal`, `missing`, `duplicate`, `drift`,
`foreign` or `unavailable`. This endpoint exists only in the test fixture. Refresh
the viewer after changing the mode. Stop the fixture process when finished.

## Next EHR decisions and acceptance work

1. **Patient and encounter navigation:** define the cohort/longitudinal browsing
   contract and test patient switching, encounter filters and reference boundaries.
   Current applications each load one fixed snapshot.
2. **Temporal visibility:** decide whether the next study stays retrospective or
   reconstructs an as-of consultation. Event time, result availability, amended
   results and export-time status need separate treatment. Current Synthea slices
   do not implement historical-state reconstruction.
3. **Clinical display review:** have a clinician compare displayed facts with raw
   resources for prescriptions versus administrations, allergies, microbiology and
   susceptibilities, result amendments, unknowns and conflicting documentation.
   Formatting tests do not establish clinical completeness or appropriateness.
4. **Longitudinal performance and history:** test larger charts, result trends,
   ordering, long attachments, explicit coverage indicators and version history.
   The current viewer loads the complete bounded snapshot; it is not a scalable
   longitudinal chart browser, and old resource versions are not fetched.
5. **Operational boundary:** keep this a loopback research sandbox. Before shared
   deployment, design authentication, authorization at the FHIR server, durable
   access auditing, backup/recovery and concurrency. In-process read-only tools are
   not a security boundary for direct server access or arbitrary agent code.

Recommended next milestone: a reviewed, read-only multi-encounter chart with
explicit encounter scope and clear medication/result history, before adding writes,
orders or autonomous clinical actions. Those changes require a separate workflow
and state design; they are not part of this test pass.
