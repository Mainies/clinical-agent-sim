# Inspect a recorded evaluation

Build a private HTML file on the machine that owns the evaluation. Open it directly in a browser. It contains source excerpts, questions, answers, private checks and recorded tool observations. Keep it and exported reviews under the same controls as the original data. Never serve it from the candidate chart application or send it to a model.

For a completed MIMIC v2 release, run this after the import and navigation checks in [the pipeline guide](MIMIC_PIPELINE.md). Use a new filename for each build.

```sh
R=outputs/mimic-local/calendar-v2-final
.venv/bin/python -m clinical_sim.benchmark_reader \
  --suite "$R/evaluation" "$R/navigation-check" \
  --out "$R/reader.private.html"
```

For the historical paired development study, use `--suite runs/view-evals/release-2 runs/view-pairs/luna-2`. Repeat the option to place both studies in the same reader. Each suite keeps its own release, chart identifiers and task denominators. MIMIC input expects the conventional import-check directory. The paired input expects completed view_compare reports. Other benchmark formats need separate adapters.

## How to read a case

1. Read the question, then the recorded answer if a model ran. Expand the trace to see the opening messages, attempted actions, arguments and rendered observations. An observation outside the final request may have been available earlier. The trace records observable behaviour. It cannot establish why a model chose an action.
2. Compare the answer to the chart table. Open the abbreviated source identifiers for full IDs and projected fields. Documentation references contain excerpts. Check the original document before judging omitted details. Hours are relative to admission. The displayed delay comparison is calculated from the two source clocks. It is a task convention.
3. Distinguish missing source evidence, failed retrieval, loss of context, arithmetic mistakes and unsupported conclusions. A cited resource may support only part of a claim. An empty view establishes the result of that scoped query.
4. Record your judgement per criterion. Export reviews before closing, check the download and load it next time. Reviews are keyed to the release, question, repeat and trace hashes. Loading replaces the current worksheet. Keep each reviewer's file separate.

The reader checks question and reference pins, recorded snapshot identity, available trace pins and inventory counts. It reads archived outcomes without re-running inference, FHIR validation or historical renderers. It excludes historical assistant annotations. The only model output shown comes from the recorded run. Review criteria come from the task specification. A completed consultation, a successful scripted retrieval and a correct answer are three different findings.
