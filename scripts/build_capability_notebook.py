"""Build a private Jupyter notebook from the saved MIMIC capability review.

Requires nbformat; --execute also needs nbclient, ipykernel, pandas and matplotlib.
No provider connection or model calls. Default outputs show aggregate data only.
"""
import argparse
import hashlib
from pathlib import Path
import sys
import textwrap


def build(report_dir, execute=False):
    import nbformat as nbf
    report_dir=Path(report_dir).resolve()
    source=report_dir/'capability-review.private.json'
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    cells=[]
    def md(text): cells.append(nbf.v4.new_markdown_cell(textwrap.dedent(text).strip()))
    def code(text): cells.append(nbf.v4.new_code_cell(textwrap.dedent(text).strip()))
    md('''
    # MIMIC EHR capability review

    **Private research notebook · fixed admission +24-hour evidence · proof of concept**

    This notebook asks **what questions the available charts can support**. It does
    not measure the performance of a candidate FHIR agent. The reviews are Luna
    annotations; neither the diagnosis references nor management rubric drafts have
    been clinically adjudicated.

    **Use:** run all cells for the cohort overview, then set `CASE_ID` in the case
    explorer. Set `SHOW_RETROSPECTIVE = True` only when you want the hidden review
    and rubric drafts. The source-chart and citation inspectors are optional.

    All inputs are saved local artifacts. No API calls, credential loading,
    FHIR imports or dataset modifications occur. Keep this notebook and any saved
    case outputs inside the ignored `outputs/` directory; private material must not
    enter the candidate chart.
    ''')
    code('''
    from pathlib import Path
    from collections import Counter
    import hashlib
    import html
    import json
    import re
    import pandas as pd
    import matplotlib.pyplot as plt
    from IPython.display import display, Markdown, HTML
    get_ipython().run_line_magic("matplotlib", "inline")

    # Set explicitly if the notebook is opened outside this repository.
    REPORT_DIR = None
    if REPORT_DIR is None:
        starts = [Path.cwd(), *Path.cwd().parents]
        candidates = [Path.cwd(), *(p / "outputs/mimic-id-screen/v0.2" for p in starts)]
        REPORT_DIR = next((p for p in candidates if (p / "capability-review.private.json").is_file()), None)
        if REPORT_DIR is None:
            raise FileNotFoundError("Set REPORT_DIR to the saved cohort directory.")
    REPORT_DIR = Path(REPORT_DIR).resolve()
    def read_local(name):
        path = (REPORT_DIR / name).resolve()
        if REPORT_DIR not in path.parents:
            raise ValueError("Path must stay inside the selected cohort.")
        return json.loads(path.read_text())
    ''')
    code(f'''
    # Pin the source report so stored notebook output cannot silently describe a different run.
    EXPECTED_REPORT_SHA256 = {digest!r}
    report_bytes = (REPORT_DIR / "capability-review.private.json").read_bytes()
    actual_sha256 = hashlib.sha256(report_bytes).hexdigest()
    if actual_sha256 != EXPECTED_REPORT_SHA256:
        raise ValueError("The report changed. Rebuild this notebook to review the new version.")
    report = json.loads(report_bytes)
    manifest = read_local("manifest.private.json")
    source_audit = read_local("audit.private.json")
    cases = {{c["id"]: c for c in report["cases"]}}
    PASS = "structure_and_pointers_pass"
    assert len(cases) == report["admissions"]
    assert len({{c["patient_cluster"] for c in cases.values()}}) == report["unique_patients"]
    assert all(c["clinical_score"] is None and c["clinical_validation"] is False for c in cases.values())
    assert source_audit["passed"], "Inspect the source audit before interpreting results."
    display(Markdown(f"**Loaded {{len(cases)}} admissions from {{report['unique_patients']}} patients.** "
                     "Repeated admissions are correlated; keep each patient together in future splits."))
    ''')
    md('''
    ## 1. What completed, and what passed the mechanical checks?

    Keep API failures, interrupted requests and invalid citations separate from
    insufficient clinical evidence. A resolving pointer confirms a location exists;
    it does **not** establish that the source supports the claim.
    ''')
    code('''
    stage_counts = pd.DataFrame({
        "Blind 24h": Counter(c["blind_audit"]["status"] for c in cases.values()),
        "Private retrospective": Counter(c["retrospective_audit"]["status"] for c in cases.values()),
    }).fillna(0).astype(int)
    stage_counts.index.name = "Review validation status"
    display(stage_counts)
    paired = sum(c["blind_audit"]["status"] == PASS and c["retrospective_audit"]["status"] == PASS
                 for c in cases.values())
    display(Markdown(f"**{paired}/{len(cases)} admissions pass both stages' mechanical checks.** "
                     "No case has a validated clinical score."))
    ax = stage_counts.T.plot.bar(stacked=True, figsize=(9, 4), rot=0,
                                color=["#3576a8", "#d28a42", "#8996a3"][:len(stage_counts)])
    ax.set(ylabel="Admissions", title="Review processing status — not clinical accuracy", ylim=(0, len(cases) + 3))
    ax.legend(title="Mechanical validation", bbox_to_anchor=(1.02, 1), loc="upper left")
    plt.tight_layout()
    plt.show()
    ''')
    md('''
    ## 2. What does the visible 24-hour chart support?

    The following counts include only blind reviews that pass structural and
    pointer checks. They describe Luna's assessment of this limited extraction,
    not whether the actual patients were diagnosable in clinical care.

    **Management protocol limitation:** the prompt offered only `limited` and
    `insufficient`. It did not test a `fully_supported` category; do not infer that
    such a category was assessed and failed.
    ''')
    code('''
    blind_cases = [c for c in cases.values() if c["blind_audit"]["status"] == PASS]
    diagnosis_counts = Counter(c["blind"]["diagnostic_level"] for c in blind_cases)
    management_counts = Counter(c["blind"]["management_support"] for c in blind_cases)
    assert dict(diagnosis_counts) == report["blind_levels_among_structurally_passing_reviews"]
    assert dict(management_counts) == report["management_among_structurally_passing_reviews"]
    denominator = len(blind_cases)
    diagnostic_table = pd.DataFrame({
        "Admissions": [diagnosis_counts.get(k, 0) for k in ["specific_diagnosis", "syndrome_only", "insufficient"]]
    }, index=["Specific diagnosis suggested", "Syndrome only", "Insufficient evidence"])
    diagnostic_table["Denominator"] = denominator
    display(diagnostic_table)
    display(pd.DataFrame({"Admissions": management_counts}).rename_axis("Management support"))
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    diagnostic_table["Admissions"].plot.barh(ax=axes[0], color="#3576a8")
    axes[0].set(title=f"Blind diagnostic support (n={denominator})", xlabel="Admissions", xlim=(0, denominator))
    pd.Series(management_counts).plot.barh(ax=axes[1], color="#779b8a")
    axes[1].set(title="Management: restricted response categories", xlabel="Admissions", xlim=(0, denominator))
    for ax in axes:
        for bar in ax.patches:
            ax.annotate(str(int(bar.get_width())), (bar.get_width(), bar.get_y() + bar.get_height()/2),
                        xytext=(4, 0), textcoords="offset points", va="center")
    plt.tight_layout()
    plt.show()
    ''')
    md('''
    ## 3. Private retrospective review: later tests and hidden references

    This material is evaluator-only. Later results do not change the fixed chart.
    A collection time is not an order time, an order does not establish performance,
    and date-only procedure codes do not provide report findings or exact availability.
    Later positive findings may relate to new complications. Categories below overlap.
    ''')
    code('''
    private_cases = [c for c in cases.values() if c["retrospective_audit"]["status"] == PASS]
    private_n = len(private_cases)
    support = Counter(c["retrospective_review"]["reference_support_at_24h"] for c in private_cases)
    recommendations = Counter(c["retrospective_review"]["review_recommendation"] for c in private_cases)
    timing = Counter()
    for c in private_cases:
        timing.update(set(t["timing_category"] for t in c["retrospective_review"]["later_test_evidence"]))
    display(Markdown(f"**Denominator: {private_n} mechanically passing private reviews.** "
                     "The private reviewer used the same model and saw the blind annotation; this is not independent adjudication."))
    display(pd.DataFrame({"Admissions": support}).rename_axis("Coded-reference support at 24h"))
    display(pd.DataFrame({"Admissions": recommendations}).rename_axis("Provisional recommendation"))
    display(pd.DataFrame({"Admissions": timing}).rename_axis("Later evidence category (nonexclusive)"))
    ''')
    md('''
    ## 4. Source coverage and missing context

    These counts describe the extraction, not the informativeness or correctness of
    its findings. ED context has weaker timing assurance. Missing medication/vital
    rows do not imply no treatment or no observations. The local demo lacks full
    clinical notes and radiology/pathology report narratives.
    ''')
    code('''
    coverage = pd.DataFrame({"Admissions with at least one row": manifest["coverage_admissions"]})
    coverage.index.name = "Extracted field"
    display(coverage)
    coverage.sort_values(coverage.columns[0]).plot.barh(figsize=(10, 5), color="#667b91", legend=False)
    plt.title(f"Source coverage across {len(cases)} admissions")
    plt.xlabel("Admissions; presence does not establish diagnostic usefulness")
    plt.xlim(0, len(cases) + 1)
    plt.tight_layout()
    plt.show()
    ''')
    md('''
    ## 5. Case index

    Invalid or missing reviews are labelled `not_assessed_review_failure`, not
    counted as clinically insufficient. The index shows no hidden diagnosis.
    ''')
    code('''
    case_index = pd.DataFrame([{
        "Case": c["id"],
        "Blind validation": c["blind_audit"]["status"],
        "Private validation": c["retrospective_audit"]["status"],
        "Differential support": c["readiness"]["differential"],
        "Management support": c["readiness"]["management"],
        "Early micro sampled / reported later": bool(c["coverage"]["micro_collected_early_reported_later"]),
        "ED chief complaint present": bool(c["coverage"]["chief_complaint"]),
    } for c in cases.values()]).set_index("Case")
    with pd.option_context("display.max_rows", len(case_index), "display.max_colwidth", 55):
        display(case_index)
    # Example subset:
    # display(case_index[case_index["Differential support"] == "syndrome_only"])
    ''')
    md('''
    ## 6. Case explorer

    Set `CASE_ID` to a value from the index (for example `"case-012"`), then rerun
    the following cell. Private review and source-chart displays are opt-in.
    All clinical text is escaped before HTML rendering. No default case narrative
    is embedded in the distributed notebook outputs.
    ''')
    code('''
    def show_json(title, value):
        display(HTML("<h4>" + html.escape(title) + "</h4><pre style='white-space:pre-wrap;overflow-wrap:anywhere'>"
                     + html.escape(json.dumps(value, indent=2, ensure_ascii=False)) + "</pre>"))

    def show_case(case_id, show_retrospective=False, show_chart=False):
        if case_id not in cases:
            raise ValueError("Choose a case ID from case_index.")
        c = cases[case_id]
        display(Markdown(f"### {case_id}"))
        show_json("Mechanical validation (not clinical validation)", {
            "blind": c["blind_audit"]["status"], "private": c["retrospective_audit"]["status"]})
        show_json("Blind annotation — inspect its validation status", c["blind"])
        show_json("Coverage", c["coverage"])
        if show_chart:
            visible = read_local(f"{case_id}/visible.json")
            show_json("Strict 24h evidence", visible["strict_24h_evidence"])
            show_json("Supplementary ED context — weaker timing assurance", visible["supplementary_context"])
        if show_retrospective:
            show_json("PRIVATE: later-test review and provisional diagnosis/management rubrics",
                      c["retrospective_review"])
            show_json("PRIVATE: source-coded reference, not adjudicated gold", read_local(f"{case_id}/private/reference.json"))
        show_json("Citation audit", {"blind": c["blind_audit"], "private": c["retrospective_audit"]})

    CASE_ID = None                 # e.g. "case-012"
    SHOW_RETROSPECTIVE = False      # reveals evaluator-only references and draft rubrics
    SHOW_CHART = False             # reveals source rows for this selected case only
    if CASE_ID is not None:
        show_case(CASE_ID, SHOW_RETROSPECTIVE, SHOW_CHART)
    else:
        display(Markdown("Select `CASE_ID` above to inspect one case."))
    ''')
    md('''
    ### Inspect a specific cited row

    Choose a case, a stage (`blind` or `review`) and a citation number below.
    This resolves the **original saved model input**, without repairing an invalid
    pointer. Retrospective-stage rows can contain hidden future information.
    ''')
    code('''
    def inspect_citation(case_id, stage, citation_number):
        if case_id not in cases or stage not in ("blind", "review"):
            raise ValueError("Choose a known case and stage.")
        audit_key = "blind_audit" if stage == "blind" else "retrospective_audit"
        citations = cases[case_id][audit_key].get("citations", [])
        if not isinstance(citation_number, int) or not 0 <= citation_number < len(citations):
            raise ValueError(f"Citation number must be between 0 and {len(citations)-1}.")
        citation = citations[citation_number]
        show_json("Saved citation audit", citation)
        request = read_local(f"{case_id}/private/{stage}.request.json")
        value = json.loads(request["input"][0]["content"])
        pointer = citation["pointer"]
        try:
            if not isinstance(pointer, str) or not pointer.startswith("/"):
                raise ValueError("Invalid JSON pointer")
            for part in pointer[1:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if isinstance(value, list):
                    if not re.fullmatch(r"0|[1-9][0-9]*", part): raise ValueError("Invalid array index")
                    value = value[int(part)]
                else:
                    value = value[part]
        except (KeyError, IndexError, TypeError, ValueError):
            display(Markdown("**Invalid source pointer. No repair or clinical conclusion applied.**"))
            return
        show_json("Cited source value — semantic support still requires review", value)

    CITATION_CASE_ID = None
    CITATION_STAGE = "blind"
    CITATION_NUMBER = 0
    if CITATION_CASE_ID is not None:
        inspect_citation(CITATION_CASE_ID, CITATION_STAGE, CITATION_NUMBER)
    ''')
    md('''
    ## 7. What to evaluate in the proof of concept

    | Task | Current use |
    |---|---|
    | Retrieval and factual chart summary | Test source fidelity and acknowledgement of missing context. MIMIC FHIR import remains pending. |
    | Differential diagnosis | Use the specificity justified by each visible chart; credit evidence and uncertainty. |
    | Management reasoning | Explore supported priorities, missing-information checks and conditional recommendations. Clinician review is needed for treatment correctness. |
    | Exact diagnosis / definitive treatment accuracy | Not established by this screening. Discharge codes and observed treatment are not sufficient gold standards. |
    | Infection prevention | Not assessed by this protocol. |

    **No candidate-agent score follows from these results.** The model reviewed
    extracted JSON directly, and input presentation changed during the run to fix
    citation handling. This was feasibility screening, not a controlled benchmark.
    ''')
    md('''
    ## 8. Audit and usage

    Usage covers saved responses only; requests without responses may still have
    incurred usage. This is not an exact billing total. Source hashes and temporal
    checks do not establish clinical validity or reconstruct historical chart versions.
    ''')
    code('''
    counts = report["counts"]
    display(pd.DataFrame([{
        "Attempted calls": counts["requests_attempted"],
        "Saved responses": counts["responses_saved"],
        "Calls allowed": manifest["max_model_calls"],
        "Blind packets matching visible evidence": counts["blind_packets_match_visible"],
        "Resolving citations": counts["citations_resolving"],
        "Invalid citations": counts["citations_invalid"],
        "Source files checked": source_audit["source_files_checked"],
    }]))
    display(pd.DataFrame([report["usage_from_saved_responses"]]))
    display(Markdown("**Usage complete:** " + str(report["usage_complete"])))
    show_json("Recorded limitations", report["limitations"])
    display(Markdown(f"Source report SHA-256: `{actual_sha256}`"))
    assert counts["requests_attempted"] <= manifest["max_model_calls"]
    assert sum(stage_counts["Blind 24h"]) == sum(stage_counts["Private retrospective"]) == len(cases)
    ''')
    nb=nbf.v4.new_notebook(cells=cells,metadata={
        'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},
        'language_info':{'name':'python','version':'3'},
        'clinical_review':{'private':True,'clinical_validation':False,'model_calls':False,
                           'source_report':'capability-review.private.json','source_sha256':digest}})
    nbf.validate(nb)
    output=report_dir/'capability-review.private.ipynb'
    nbf.write(nb,output);output.chmod(0o600)
    if execute:
        from nbclient import NotebookClient
        from jupyter_client import KernelManager
        km=KernelManager(kernel_name='python3')
        km.kernel_spec.argv=[sys.executable,'-m','ipykernel_launcher','-f','{connection_file}']
        client=NotebookClient(nb,km=km,timeout=120,resources={'metadata':{'path':str(report_dir)}})
        try:
            client.execute()
        finally:
            if km.has_kernel: km.shutdown_kernel(now=True)
        nbf.validate(nb)
        nbf.write(nb,output);output.chmod(0o600)
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report_dir',type=Path);parser.add_argument('--execute',action='store_true')
    args=parser.parse_args();print(build(args.report_dir,args.execute))
