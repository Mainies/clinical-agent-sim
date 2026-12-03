"""Build a private, evidence-support report from saved reviews, with no API calls."""
import argparse
from collections import Counter
import html
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts import screen_mimic_id as screen
from scripts.continue_mimic_screen import load_stage


def summarize(root):
    root=Path(root);m=json.loads((root/'manifest.private.json').read_text())
    counts=Counter();blind_levels=Counter();management=Counter();reference_support=Counter()
    recommendations=Counter();timing=Counter();usage=Counter();cases=[];ledger=[]
    for case in m['cases']:
        p=root/case['id'];d=p/'private'
        blind,ba=load_stage(d,'blind');review,ra=load_stage(d,'review')
        # Keep budget/transport failures from continuation in the per-case report.
        log_path=d/'review-log.json'
        if log_path.exists():
            logged=json.loads(log_path.read_text())
            if blind is None: ba=logged['blind_audit']
            if review is None: ra=logged['retrospective_audit']
        row={'id':case['id'],'patient_cluster':case['patient_cluster'],
             'coverage':case['counts'],'blind':blind,'blind_audit':ba,
             'retrospective_review':review,'retrospective_audit':ra,
             'clinical_score':None,'clinical_validation':False}
        for stage,value,audit in [('blind',blind,ba),('review',review,ra)]:
            counts[stage+':'+audit['status']]+=1
            if value is not None: counts[stage+':parsed_annotations']+=1
            for citation in audit.get('citations',[]):
                counts['citations_resolving' if citation['resolves'] else 'citations_invalid']+=1
            request=d/f'{stage}.request.json';response=d/f'{stage}.response.json'
            if request.exists():
                req=json.loads(request.read_text())
                packet=json.loads(req['input'][0]['content'])
                if stage=='blind':
                    # Positive allowlist of complete top-level fields. Do not
                    # assert that absent-looking words imply absence of leakage.
                    original=json.loads((p/'visible.json').read_text())
                    def strip_labels(v):
                        if isinstance(v,dict): return {k:strip_labels(x) for k,x in v.items() if k!='_evidence_pointer'}
                        if isinstance(v,list): return [strip_labels(x) for x in v]
                        return v
                    if strip_labels(packet)!=original: raise ValueError('Blind request is not the fixed public packet')
                    counts['blind_packets_match_visible']+=1
                if req.get('store') is not False: raise ValueError('API storage was not disabled')
                counts['requests_attempted']+=1
                if response.exists():
                    saved=json.loads(response.read_text())
                    usage.update({k:v for k,v in (saved.get('usage') or {}).items() if isinstance(v,int)})
                    counts['responses_saved']+=1
                ledger.append({'case':case['id'],'stage':stage,'request_sha256':screen.sha(request),
                    'response_sha256':screen.sha(response) if response.exists() else None,
                    'input_bytes':len(req['input'][0]['content'].encode()),'max_output_tokens':req['max_output_tokens'],
                    'validation':audit['status']})
        if ba['status']=='structure_and_pointers_pass':
            blind_levels[blind['diagnostic_level']]+=1
            management[blind['management_support']]+=1
        if ra['status']=='structure_and_pointers_pass':
            reference_support[review['reference_support_at_24h']]+=1
            recommendations[review['review_recommendation']]+=1
            timing.update(set(t['timing_category'] for t in review['later_test_evidence']))
        row['readiness']={
            'chart_retrieval_and_summary':'Proof-of-concept candidate; missing narrative limits completeness. FHIR import pending.',
            'differential':blind['diagnostic_level'] if ba['status']=='structure_and_pointers_pass' else 'not_assessed_review_failure',
            'management':blind['management_support'] if ba['status']=='structure_and_pointers_pass' else 'not_assessed_review_failure',
            'exact_diagnosis_scoring':'Not validated; discharge coding is a retrospective reference, not adjudicated gold.',
            'rubric_status':'Draft requires clinical and citation review' if review else 'Draft unavailable',
            'infection_prevention':'Not assessed by this protocol'}
        cases.append(row)
    if counts['requests_attempted']>m['max_model_calls']: raise ValueError('Exceeded overall request cap')
    result={'scope':'Available-EHR task support, not candidate performance','clinical_validation':False,
        'admissions':len(cases),'unique_patients':m['unique_patients'],'counts':dict(counts),
        'blind_levels_among_structurally_passing_reviews':dict(blind_levels),
        'management_among_structurally_passing_reviews':dict(management),
        'reference_support_among_structurally_passing_reviews':dict(reference_support),
        'recommendations_among_structurally_passing_reviews':dict(recommendations),
        'later_test_categories_among_structurally_passing_reviews':dict(timing),
        'usage_from_saved_responses':dict(usage),'usage_complete':counts['requests_attempted']==counts['responses_saved'],
        'limitations':['Same Luna model for both stages; no independent clinician adjudication.',
            'The protocol forced management ratings to limited or insufficient; it did not test a fully-supported category.',
            'Source pointers resolving does not establish clinical truth or that the cited row supports a claim.',
            'Input presentation changed during the run to add explicit row pointers; this is feasibility screening, not a controlled benchmark.',
            'Unscored review failures stay separate from insufficient clinical evidence.',
            'No candidate FHIR agent was run on these MIMIC charts.'],
        'cases':cases,'request_ledger':ledger}
    screen.write(root/'capability-review.private.json',result)
    esc=lambda x:html.escape(str(x),quote=True)
    rows=[]
    for c in cases:
        b=c['blind'] or {};r=c['retrospective_review'] or {}
        summary=b.get('summary','Blind review unavailable; do not infer chart insufficiency.')
        rows.append('<article id="'+c['id']+'"><h2>'+c['id']+'</h2><p>'+esc(summary)+'</p>'
            +'<p><b>Blind validation:</b> '+esc(c['blind_audit']['status'])+' · <b>Private validation:</b> '+esc(c['retrospective_audit']['status'])+'</p>'
            +'<p><b>Chart-supported differential:</b> '+esc(c['readiness']['differential'])+' · <b>Management:</b> '+esc(c['readiness']['management'])+'</p>'
            +'<p><b>Proposed question:</b> '+esc(b.get('useful_question','Not available'))+'</p>'
            +'<p><b>Missing discriminators:</b> '+esc('; '.join(b.get('missing_discriminators',[])))+'</p>'
            +'<p><b>Management limits:</b> '+esc(b.get('management_limits','Not assessed'))+'</p>'
            +'<details><summary>Later-test review and hidden rubric drafts — unvalidated</summary><pre>'+esc(json.dumps(r,indent=2,ensure_ascii=False))+'</pre></details>'
            +'<details><summary>Validation findings and exact source pointers</summary><pre>'+esc(json.dumps({'blind':c['blind_audit'],'review':c['retrospective_audit']},indent=2))+'</pre></details>'
            +'<p><a href="review.private.html#'+c['id']+'">Original 24h evidence</a> · <a href="'+c['id']+'/private/trajectory.html">Private source timeline</a></p></article>')
    stats={k:v for k,v in result.items() if k not in {'cases','request_ledger'}}
    document='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MIMIC chart capability review</title><style>body{font:16px/1.6 system-ui;background:#f3f6fa;color:#183047;max-width:1100px;margin:auto;padding:24px}article{background:white;border:1px solid #d7e0e9;padding:24px;margin:18px 0;border-radius:10px}h1{line-height:1.2}summary{cursor:pointer;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:65vh;overflow:auto;background:#edf2f7;padding:16px;font-size:13px}a{color:#165c9c}.warning{background:#fff2d7;padding:16px;border-radius:8px}table{border-collapse:collapse;width:100%;background:white}td,th{padding:12px;border:1px solid #d7e0e9;text-align:left}</style>
<h1>What can these charts support?</h1><p>43 admissions · 26 patients · fixed 24-hour evidence · private proof-of-concept review</p>
<p class="warning"><b>This is not a candidate-agent performance score.</b> Review annotations and rubric drafts are not clinically validated. Invalid citations and missing API responses are review failures, not clinical outcomes. Private material must not enter the candidate chart.</p>
<table><thead><tr><th>Task</th><th>Current use</th></tr></thead><tbody>
<tr><td>Chart retrieval and factual summary</td><td>Suitable direction for a proof of concept; judge fidelity to available records and acknowledge missing narratives. FHIR import remains pending.</td></tr>
<tr><td>Differential diagnosis</td><td>Use case-specific supported specificity and uncertainty. Do not require every case to yield a hidden discharge diagnosis.</td></tr>
<tr><td>Management reasoning</td><td>Explore prioritization and missing-information awareness. Exact treatment gold requires clinical review.</td></tr>
<tr><td>Exact diagnosis / treatment accuracy</td><td>Not established by this screen. Retrospective codes and actual treatment are not sufficient gold standards.</td></tr>
<tr><td>Infection prevention</td><td>Not assessed by this review protocol.</td></tr></tbody></table>
<details><summary>Run totals, denominators and limitations</summary><pre>'''+esc(json.dumps(stats,indent=2,ensure_ascii=False))+'</pre></details>'+''.join(rows)+'</html>'
    (root/'capability-review.private.html').write_text(document);(root/'capability-review.private.html').chmod(0o600)
    return stats


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);a=p.parse_args()
    print(json.dumps(summarize(a.root),indent=2))
