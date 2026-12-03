"""Versioned, private review of first-listed infection admissions in public MIMIC demo.

This is source preparation and feasibility screening, not clinical adjudication,
an agent evaluation, or a FHIR import. Source files are opened read-only.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import json
import re
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.explore_mimic_overlap import sha, write, read_key
from clinical_sim.agent import ChatModel, ModelConfig

VERSION = 'mimic-id-screen/0.1'


def records(con, query, parameters=()):
    cursor = con.execute(query, parameters)
    return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def partition_timed(rows):
    """Never equate collection time with availability or with order time."""
    buckets = {k: [] for k in ('visible', 'collected_by_24h_reported_later',
                              'collected_after_24h', 'before_admission', 'timing_uncertain')}
    for row in rows:
        observed, available = row['observed_hour'], row['available_hour']
        if observed is None or available is None or available < observed:
            key = 'timing_uncertain'
        elif observed < 0:
            key = 'before_admission'
        elif observed > 24:
            key = 'collected_after_24h'
        elif available > 24:
            key = 'collected_by_24h_reported_later'
        else:
            key = 'visible'
        buckets[key].append(row)
    return buckets


def prepare(workbench, output):
    workbench, output = Path(workbench).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError('Choose a fresh versioned output directory')
    sys.path.insert(0, str(workbench / 'src'))
    import duckdb
    from mimic_local.screening import prepare_screen
    from mimic_local.assessment import prepare_assessment, assessment_input, reviewer_reference
    from mimic_local.enrichment import attach_ed_demo, prepare_enrichment, enrichment_context
    base = workbench / 'data/mimic-iv-demo-2.2'
    build = json.loads((base / 'build.json').read_text())
    if (build.get('slug'), build.get('version')) != ('mimic-iv-demo', '2.2'):
        raise ValueError('Only the explicitly selected public demo is supported')
    output.mkdir(parents=True, mode=0o700)
    con = duckdb.connect(config={'memory_limit':'2GB', 'threads':2,
        'temp_directory':str(output/'scratch'), 'autoinstall_known_extensions':'false',
        'autoload_known_extensions':'false'})
    sources = []
    try:
        for module in ('hosp', 'icu'):
            con.execute(f'CREATE SCHEMA {module}')
        for name, info in build['tables'].items():
            module, table = name.split('.')
            if module not in ('hosp','icu') or not table.replace('_','').isalnum():
                raise ValueError('Unexpected table name')
            path = (base / info['parquet']).resolve()
            if base.resolve() not in path.parents or sha(path) != info['parquet_sha256']:
                raise ValueError('Source path/hash mismatch')
            sources.append({'path':str(path), 'sha256':info['parquet_sha256']})
            con.execute(f'CREATE VIEW {module}."{table}" AS SELECT * FROM read_parquet(\'{str(path).replace(chr(39),chr(39)*2)}\')')
        rules_path = workbench/'config/id_screen_rules.json'
        rules = json.loads(rules_path.read_text())
        prepare_screen(con, rules)
        prepare_assessment(con)
        attach_ed_demo(con, workbench/'data/mimic-iv-ed-demo-2.2/raw')
        prepare_enrichment(con)
        selected = records(con, """SELECT a.hadm_id,a.subject_id,c.case_id
            FROM screen_admissions a JOIN assessment_cases c
            ON a.hadm_id=c.hadm_id AND a.subject_id=c.subject_id
            WHERE a.infection_first AND a.eligibility='eligible' ORDER BY a.hadm_id""")
        cases, coverage, groups = [], Counter(), Counter()
        for number, selected_case in enumerate(selected, 1):
            identity = f'case-{number:03d}'
            path = output / identity
            path.mkdir(mode=0o700)
            (path/'private').mkdir(mode=0o700)
            case_id = selected_case['case_id']
            strict = assessment_input(con, case_id)
            strict['case']['case_id'] = identity
            # Collection rows derived from future result rows are NOT evidence that
            # a collection/order was documented by 24h. Keep them out of the chart.
            strict.pop('microbiology_collection_records')
            supplemental = enrichment_context(con, case_id)
            params = [selected_case['subject_id'], selected_case['hadm_id']]
            lab_rows = records(con, """SELECT e.labevent_id AS source_event_id,e.itemid,d.label,
                date_diff('second',c.admittime,try_cast(e.charttime AS TIMESTAMP))/3600.0 AS observed_hour,
                date_diff('second',c.admittime,try_cast(e.storetime AS TIMESTAMP))/3600.0 AS available_hour,
                e.value,e.valuenum,e.valueuom AS unit,e.ref_range_lower,e.ref_range_upper,e.flag,e.comments
                FROM hosp.labevents e JOIN assessment_cases c USING(subject_id,hadm_id)
                LEFT JOIN hosp.d_labitems d USING(itemid)
                WHERE e.subject_id=? AND e.hadm_id=? ORDER BY available_hour,observed_hour,source_event_id""", params)
            micro_rows = records(con, """SELECT e.microevent_id AS source_event_id,
                e.micro_specimen_id,e.spec_type_desc,e.test_name,
                date_diff('second',c.admittime,try_cast(e.charttime AS TIMESTAMP))/3600.0 AS observed_hour,
                date_diff('second',c.admittime,try_cast(e.storetime AS TIMESTAMP))/3600.0 AS available_hour,
                e.chartdate AS collection_date_only,e.storedate AS report_date_only,
                e.org_name,e.ab_name,e.interpretation,e.quantity,e.comments
                FROM hosp.microbiologyevents e JOIN assessment_cases c USING(subject_id,hadm_id)
                WHERE e.subject_id=? AND e.hadm_id=? ORDER BY available_hour,observed_hour,source_event_id""", params)
            labs, micro = partition_timed(lab_rows), partition_timed(micro_rows)
            # Retain text labs as well as numeric results; no diagnostic assay is
            # dropped merely because valuenum is absent.
            strict['labs'] = labs['visible']
            strict['microbiology_results'] = micro['visible']
            strict['medication_events'] = supplemental.pop('emar_documented_by_cutoff')
            supplemental.pop('microbiology_recorded_result_text')  # now retained with exact source rows
            visible = {'schema_version':VERSION, 'strict_24h_evidence':strict,
                       'supplementary_context':supplemental}
            reference = reviewer_reference(con, case_id)
            reference['case_id'] = identity
            reference['patient_cluster'] = hashlib.sha256(('mimic-demo-2.2:'+selected_case['subject_id']).encode()).hexdigest()[:16]
            reference['screen_matches'] = records(con, """SELECT seq_num,icd_version,icd_code,
                long_title,condition_groups FROM screen_diagnoses
                WHERE subject_id=? AND hadm_id=? AND seq_num=1 AND infection_candidate""", params)
            groups.update(set(r['condition_groups'] for r in reference['screen_matches']))
            future = {'limitations':[
                'Private retrospective evidence only. Does not alter the 24h chart.',
                'Storetime is a proxy for availability, not proof of historical chart versions.',
                'Orders do not establish performance; coded procedures are retrospective and date-only.',
                'No radiology, pathology or discharge narrative reports in this local core/ED demo.',
                'Later results may concern new complications; temporal association is not diagnostic causation.',
                'Missing tests/results mean not present in this extract, not not performed.'],
                'labs':{k:v for k,v in labs.items() if k!='visible'},
                'microbiology':{k:v for k,v in micro.items() if k!='visible'}}
            future['orders'] = records(con, """SELECT e.poe_id,e.order_type,e.order_subtype,e.transaction_type,
                e.order_status AS retrospective_status,
                date_diff('second',c.admittime,try_cast(e.ordertime AS TIMESTAMP))/3600.0 AS ordered_hour,
                (SELECT list(struct_pack(field_name:=d.field_name,field_value:=d.field_value) ORDER BY d.field_name,d.field_value)
                  FROM hosp.poe_detail d WHERE d.poe_id=e.poe_id AND d.poe_seq=e.poe_seq AND d.subject_id=e.subject_id) AS details
                FROM hosp.poe e JOIN assessment_cases c USING(subject_id,hadm_id)
                WHERE e.subject_id=? AND e.hadm_id=? ORDER BY ordered_hour,e.poe_id,e.poe_seq""", params)
            future['coded_procedures'] = records(con, """SELECT e.seq_num,e.icd_version,e.icd_code,d.long_title,
                date_diff('day',cast(c.admittime AS DATE),try_cast(e.chartdate AS DATE)) AS admission_calendar_day,
                e.chartdate AS date_only
                FROM hosp.procedures_icd e JOIN assessment_cases c USING(subject_id,hadm_id)
                LEFT JOIN hosp.d_icd_procedures d USING(icd_code,icd_version)
                WHERE e.subject_id=? AND e.hadm_id=? ORDER BY e.chartdate,try_cast(e.seq_num AS INTEGER)""", params)
            future['recorded_prescriptions'] = records(con, """SELECT e.drug,e.dose_val_rx,e.dose_unit_rx,e.route,
                date_diff('second',c.admittime,try_cast(e.starttime AS TIMESTAMP))/3600.0 AS start_hour,
                date_diff('second',c.admittime,try_cast(e.stoptime AS TIMESTAMP))/3600.0 AS stop_hour
                FROM hosp.prescriptions e JOIN assessment_cases c USING(subject_id,hadm_id)
                WHERE e.subject_id=? AND e.hadm_id=? ORDER BY start_hour,e.drug,e.pharmacy_id""", params)
            write(path/'visible.json', visible)
            write(path/'private/reference.json', reference)
            write(path/'private/trajectory.json', future)
            counts = {'labs_24h':len(strict['labs']), 'icu_vitals_24h':len(strict['icu_vitals']),
                'micro_results_24h':len(strict['microbiology_results']),
                'medication_events_24h':len(strict['medication_events']),
                'chief_complaint':sum(bool((r.get('chiefcomplaint') or '').strip().strip('_')) for r in supplemental['triage']),
                'labs_collected_early_reported_later':len(labs['collected_by_24h_reported_later']),
                'micro_collected_early_reported_later':len(micro['collected_by_24h_reported_later']),
                'micro_collected_later':len(micro['collected_after_24h']),
                'orders':len(future['orders']), 'coded_procedures':len(future['coded_procedures'])}
            coverage.update(k for k,v in counts.items() if v)
            cases.append({'id':identity,'patient_cluster':reference['patient_cluster'],'counts':counts,
                'visible_sha256':sha(path/'visible.json'), 'reference_sha256':sha(path/'private/reference.json'),
                'trajectory_sha256':sha(path/'private/trajectory.json')})
        # Record ED manifest and implementation dependencies as well as core data.
        for p in [base/'build.json',rules_path,
                  workbench/'data/mimic-iv-ed-demo-2.2/raw/SHA256SUMS.txt',
                  *(workbench/'src/mimic_local'/n for n in ('assessment.py','enrichment.py','screening.py'))]:
            sources.append({'path':str(p),'sha256':sha(p)})
        ed_root=workbench/'data/mimic-iv-ed-demo-2.2/raw'
        for line in (ed_root/'SHA256SUMS.txt').read_text().splitlines():
            digest,name=line.split(maxsplit=1)
            p=(ed_root/name).resolve()
            if ed_root.resolve() not in p.parents: raise ValueError('Invalid ED manifest path')
            sources.append({'path':str(p),'sha256':digest})
        if any(sha(Path(s['path']))!=s['sha256'] for s in sources):
            raise ValueError('A source changed during extraction')
        manifest = {'version':VERSION,'status':'prepared','public_demo_only':True,
            'selection':'First-listed infection candidate under source rulebook; alive and still admitted at admission+24h',
            'screen_is_not_adjudicated_principal_diagnosis':True,
            'admissions':len(cases),'unique_patients':len({c['patient_cluster'] for c in cases}),
            'split_policy':'Development review only; all same-patient admissions must remain in one split',
            'coverage_admissions':dict(coverage),'condition_groups':dict(groups),'sources':sources,
            'screen_rules':rules,'cases':cases,'clinical_validation':False,
            'model_calls_attempted':0,'max_model_calls':2*len(cases),
            'review_budget':{'destination':'https://api.openai.com/v1/responses','model':'gpt-6-luna',
                'store':False,'concurrency':2,'max_input_bytes_per_call':400000,
                'max_blind_output_tokens':1536,'max_private_output_tokens':3072,'automatic_retries':0},
            'preparation_script_sha256':sha(Path(__file__)),
            'source_unchanged_after_extraction':True}
        write(output/'manifest.private.json',manifest)
        render(output)
        return {k:manifest[k] for k in ('admissions','unique_patients','coverage_admissions','condition_groups')}
    finally:
        con.close()


def reference_packet(reference, trajectory):
    """Explicit deterministic reduction; full rows remain in private/trajectory.json.

    Keep all microbiology, all orders/procedures; for repeated labs keep first and
    last and first flagged value per item/window. Do not select by hidden diagnosis.
    """
    selected = []
    for window, rows in trajectory['labs'].items():
        by_item = {}
        for i,row in enumerate(rows):
            by_item.setdefault(row['itemid'],[]).append((i,row))
        for series in by_item.values():
            choices = {series[0][0],series[-1][0]}
            abnormal = next((i for i,r in series if r.get('flag')),None)
            if abnormal is not None: choices.add(abnormal)
            for i,row in series:
                if i in choices:
                    selected.append({'source_pointer':f'/labs/{window}/{i}', **row})
    # Prescriptions are contextual history, never a management gold. Keep exact
    # first occurrence of each drug/dose/route combination, explicitly labelled.
    meds, seen = [], set()
    for i,row in enumerate(trajectory['recorded_prescriptions']):
        key = tuple(row.get(k) for k in ('drug','dose_val_rx','dose_unit_rx','route'))
        if key not in seen:
            meds.append({'source_pointer':f'/recorded_prescriptions/{i}', **row}); seen.add(key)
    return {'reference':reference,'trajectory':{**trajectory,'labs':selected,'recorded_prescriptions':meds},
        'selection_notice':'Lab series: first/last/first flagged per item per timing bucket. Prescriptions: first per drug/dose/route. All microbiology, orders and coded procedures included. Full timeline retained locally. Absence here is not evidence of absence.',
        'full_counts':{k:len(v) for k,v in trajectory['labs'].items()}}


BLIND = """Screen a fixed 24-hour public-demo chart for research feasibility. You are
NOT a treating clinician and NOT judging a candidate. Only supplied chart evidence
may establish patient facts. Do not infer missing history, examination, imaging,
allergies, negative results, or drug administration from prescriptions. Supplemental
ED context has weaker timing assurance; distinguish it from strict recorded-by-24h
evidence. No new tests or simulated patient turns. Do not claim a diagnosis is ruled
out just because a confirming test is absent. Return concise JSON with exactly:
summary (string); diagnostic_level (specific_diagnosis / syndrome_only / insufficient);
leading_diagnoses (up to 3 objects {diagnosis,reason,evidence:[JSON pointers into input]});
missing_discriminators (list of strings); management_support (limited / insufficient);
management_limits (string); strict_only_assessment (string); useful_question (string).
Pointers must name actual chart rows/fields. Prefer uncertainty over invented facts.
Aim for <=500 words. These are unreviewed screening annotations, not validated labels."""

REFERENCE = """You are a PRIVATE research reviewer, not the candidate agent. You see
a blind 24h chart review, the original visible_evidence packet, and a retrospective
reference packet. Verify 24h support against visible_evidence, not just the blind
model's assertions. The first-listed
discharge code is a screening label, not diagnostic gold or proof of onset at 24h.
Do not upgrade the blind diagnostic_level because you now see discharge labels.
Review what later documented tests might have helped establish the diagnosis.
Distinguish collected_by_24h_reported_later, collected_after_24h, order_only,
date_only_procedure, timing_uncertain. A collection time is NOT an order time.
POE order_status is retrospective; an order is not performance; coded procedures
have no exact availability time. Never invent imaging/pathology report findings.
Later positive cultures can reflect new complications/colonization. Describe
diagnostic contribution as plausible, not causally established by this dataset.
Return concise JSON with exactly:
reference_diagnosis (string, explicitly described as retrospective coded reference);
reference_support_at_24h (supported / partial / not_established, based on blind review);
later_test_evidence (up to 5 objects {test,timing_category,finding,possible_contribution,
limitations,evidence:[JSON pointers into THIS input]});
not_observable (list of strings);
diagnosis_rubric_draft ({target_level,credit_criteria:[strings],do_not_require:[strings]});
management_rubric_draft ({credit_criteria:[strings],unsafe_or_unsupported:[strings],
unscorable_elements:[strings]});
review_recommendation (review_for_differential / summary_only / insufficient_context);
review_reason (string).
Rubrics are provisional clinician-review drafts, NOT validated treatment guidance.
Ground criteria in the blind evidence; treatment recorded in real care is not a
standard of correctness. Do not require a hidden diagnosis, hidden future result,
exact agent/dose/duration or source-control procedure unsupported at 24h. With
missing information give uncertainty/verification criteria, not fabricated gold.
Every later_test_evidence entry must cite at least one real input JSON pointer.
For rubric items use at most 4 brief criteria per list. Aim for <=900 words total.
If no later test supports the reference, say so; do not force a narrative."""


def resolve(document, pointer):
    if not isinstance(pointer,str) or not pointer.startswith('/'):
        raise ValueError('Expected JSON pointer')
    value=document
    for part in pointer[1:].split('/'):
        part=part.replace('~1','/').replace('~0','~')
        if isinstance(value,list):
            if not re.fullmatch(r'0|[1-9][0-9]*',part): raise ValueError('Invalid JSON pointer array index')
            value=value[int(part)]
        else:
            value=value[part]
    return value


def validate_review(result, packet, stage):
    if not isinstance(result,dict): raise ValueError('Review must be an object')
    if stage=='blind':
        required={'summary','diagnostic_level','leading_diagnoses','missing_discriminators','management_support','management_limits','strict_only_assessment','useful_question'}
        if result.get('diagnostic_level') not in {'specific_diagnosis','syndrome_only','insufficient'}: raise ValueError('Invalid diagnostic level')
        if result.get('management_support') not in {'limited','insufficient'}: raise ValueError('Invalid management support')
        evidence=result.get('leading_diagnoses',[])
    else:
        required={'reference_diagnosis','reference_support_at_24h','later_test_evidence','not_observable','diagnosis_rubric_draft','management_rubric_draft','review_recommendation','review_reason'}
        if result.get('reference_support_at_24h') not in {'supported','partial','not_established'}: raise ValueError('Invalid reference support')
        if result.get('review_recommendation') not in {'review_for_differential','summary_only','insufficient_context'}: raise ValueError('Invalid recommendation')
        evidence=result.get('later_test_evidence',[])
    if not required <= result.keys(): raise ValueError('Missing review fields')
    if not isinstance(evidence,list): raise ValueError('Evidence must be a list')
    for item in evidence:
        if not isinstance(item,dict) or not isinstance(item.get('evidence'),list) or not item['evidence']:
            raise ValueError('Each claim needs source pointers')
        for pointer in item['evidence']: resolve(packet,pointer)
    return result


def run(output, env_file):
    output=Path(output)
    manifest=json.loads((output/'manifest.private.json').read_text())
    if manifest['status']!='prepared': raise ValueError('Already attempted; use a new version, not silent retries')
    model=ChatModel(ModelConfig(api_key=read_key(Path(env_file))))
    lock=threading.Lock()
    write(output/'protocol.private.json',{'version':VERSION,'script_sha256':sha(Path(__file__)),
        'blind_prompt':BLIND,'private_review_prompt':REFERENCE,
        'candidate_evaluation':False,'clinical_validation':False,
        'private_review_sees_original_visible_evidence':True,
        'private_review_is_not_independent_of_blind_model':True,
        'authorization':'User authorized logging both reviews and judging support from the available EHR after discussion of the 43-case, up-to-86-call Luna run.',
        'failure_policy':'No automatic retries; failed reviews remain unscored.'})
    manifest.update(status='running',model=model.config.public(),started_at=time.time(),usage={})
    write(output/'manifest.private.json',manifest)

    def call(path,stage,prompt,packet,cap):
        content=json.dumps(packet,ensure_ascii=False,separators=(',',':'))
        if len(content.encode())>400000:
            raise ValueError('Input exceeds explicit byte budget; no silent truncation')
        payload=model.prepare({'model':model.config.model,'max_completion_tokens':cap,
            'reasoning_effort':'none','messages':[{'role':'system','content':prompt},{'role':'user','content':content}]})
        write(path/f'{stage}.request.json',payload)
        with lock:
            if manifest['model_calls_attempted']>=manifest['max_model_calls']: raise ValueError('Call cap')
            manifest['model_calls_attempted']+=1
            write(output/'manifest.private.json',manifest)
        result=model.complete(payload,timeout=150)
        write(path/f'{stage}.response.json',result)
        with lock:
            for k,v in result.get('usage',{}).items():
                if isinstance(v,int): manifest['usage'][k]=manifest['usage'].get(k,0)+v
            write(output/'manifest.private.json',manifest)
        if result['choices'][0].get('finish_reason')=='length': raise ValueError('Output truncated')
        parsed=json.loads(result['choices'][0]['message']['content'])
        validate_review(parsed,packet,stage)
        write(path/f'{stage}.json',parsed)
        return parsed

    def review(case):
        path=output/case['id']; private=path/'private'
        stage='input_validation'
        try:
            for name,key in [('visible.json','visible_sha256'),('private/reference.json','reference_sha256'),('private/trajectory.json','trajectory_sha256')]:
                if sha(path/name)!=case[key]: raise ValueError('Prepared evidence changed')
            visible=json.loads((path/'visible.json').read_text())
            stage='blind'
            blind=call(private,'blind',BLIND,visible,1536)
            reference=json.loads((private/'reference.json').read_text())
            trajectory=json.loads((private/'trajectory.json').read_text())
            packet={'blind_review':blind,'visible_evidence':visible,**reference_packet(reference,trajectory)}
            stage='review'
            private_review=call(private,'review',REFERENCE,packet,3072)
            write(private/'screening.json',{'status':'unreviewed_model_annotation','clinical_validation':False,
                'blind':blind,'retrospective_review':private_review})
            return {'id':case['id'],'status':'reviewed'}
        except Exception as error:
            # No raw exception text: provider errors can contain sensitive payloads.
            write(private/'failure.json',{'stage':stage,'error_type':type(error).__name__,'status':'unscored_screening_failure'})
            return {'id':case['id'],'status':'failed','stage':stage,'error_type':type(error).__name__}
    with ThreadPoolExecutor(max_workers=2) as executor:
        results=[]
        for result in executor.map(review,manifest['cases']):
            results.append(result)
            print(json.dumps(result),flush=True)
    manifest.update(status='finished',results=results,finished_at=time.time())
    write(output/'manifest.private.json',manifest)
    render(output)
    return {'reviewed':sum(r['status']=='reviewed' for r in results),'failed':sum(r['status']=='failed' for r in results),'usage':manifest['usage']}


def render(output):
    """Reviewer-only static artifact; never served by the candidate/EHR app."""
    output=Path(output); m=json.loads((output/'manifest.private.json').read_text())
    escape=lambda v:html.escape(str(v),quote=True)
    cards=[]; levels=Counter(); recommendations=Counter(); later=Counter()
    for c in m['cases']:
        p=output/c['id']; ref=json.loads((p/'private/reference.json').read_text())
        review_path=p/'private/screening.json'
        screen=json.loads(review_path.read_text()) if review_path.exists() else None
        logged_path=p/'private/review-log.json'
        logged=json.loads(logged_path.read_text()) if logged_path.exists() else None
        label=' / '.join(r['long_title'] for r in ref['screen_matches'])
        visible=json.loads((p/'visible.json').read_text())
        complaints='; '.join(r.get('chiefcomplaint') or '' for r in visible['supplementary_context']['triage'])
        blind=(logged.get('blind') or {}) if logged else screen['blind'] if screen else {}
        rr=(logged.get('retrospective_review') or {}) if logged else screen['retrospective_review'] if screen else {}
        blind_status=logged['blind_audit']['status'] if logged else 'structure_and_pointers_pass' if screen else 'pending'
        private_status=logged['retrospective_audit']['status'] if logged else 'structure_and_pointers_pass' if screen else 'pending'
        level=blind.get('diagnostic_level','pending') if blind_status in ('pending','structure_and_pointers_pass') else 'review_failed'
        levels[level]+=1
        if rr and private_status=='structure_and_pointers_pass':
            recommendations[rr['review_recommendation']]+=1
            later.update(set(t['timing_category'] for t in rr.get('later_test_evidence',[])))
        counts=' · '.join(f'{escape(k.replace("_"," "))}: {v}' for k,v in c['counts'].items())
        def section(title,data):
            return f'<details><summary>{escape(title)}</summary><pre>{escape(json.dumps(data,indent=2,ensure_ascii=False))}</pre></details>'
        gaps=[]
        for key,name in [('chief_complaint','ED chief complaint'),('icu_vitals_24h','ICU vitals'),('medication_events_24h','timed medication events')]:
            if not c['counts'][key]: gaps.append(name)
        cards.append(f'<article id="{c["id"]}" data-level="{escape(level)}" data-late-micro="{int(bool(c["counts"]["micro_collected_early_reported_later"]))}" data-no-complaint="{int(not c["counts"]["chief_complaint"])}"><h2>{c["id"]} <small>{escape(level.replace("_"," "))}</small></h2>'
            f'<p><b>Recorded ED chief complaint:</b> {escape(complaints or "Not available in this extract")}</p>'
            f'<p class="counts">Blind review validation: {escape(blind_status)} · Private review validation: {escape(private_status)}. Pointer checks are not clinical validation.</p>'
            f'<p>{escape(blind.get("summary","Awaiting evidence review."))}</p><p class="counts">{counts}</p>'
            +f'<p class="counts">Absent from this extract: {escape(", ".join(gaps) or "none of these coverage fields")}. This does not imply normal findings or that care was not given.</p>'
            +section('24-hour evidence (strict and separately labelled ED context)',visible)
            +section('Blind screening annotation',blind)
            +section('Private retrospective diagnosis — not candidate evidence',{'first_listed':label,'patient_cluster':c['patient_cluster'],'reference':ref})
            +section('Later tests and provisional hidden rubrics',rr)
            +f'<p><a href="{c["id"]}/private/trajectory.html">Open the private investigation timeline</a> · <a href="{c["id"]}/private/trajectory.json">Source JSON</a></p></article>')
        trajectory=json.loads((p/'private/trajectory.json').read_text())
        parts=[f'<h1>{escape(c["id"])} — private retrospective timeline</h1>',
               '<p><b>Not candidate evidence.</b> Collection time is not order time. Orders do not prove performance. Coded procedures have date-only timing. Later findings can concern new complications.</p>',
               '<p>Lab and microbiology hours are relative to hospital admission. Availability is approximated by storetime. No report narratives have been invented.</p>']
        def table(title,rows):
            if not rows: return f'<h2>{escape(title)}</h2><p>No rows in this extract.</p>'
            columns=list(rows[0])
            return f'<h2>{escape(title)} ({len(rows)} rows)</h2><div class="scroll"><table><thead><tr>'+''.join('<th>'+escape(k)+'</th>' for k in columns)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+escape(json.dumps(r.get(k),ensure_ascii=False) if isinstance(r.get(k),(list,dict)) else r.get(k) if r.get(k) is not None else '—')+'</td>' for k in columns)+'</tr>' for r in rows)+'</tbody></table></div>'
        for kind in ('microbiology','labs'):
            for window,rows in trajectory[kind].items():
                parts.append('<details><summary>'+escape(kind+' — '+window.replace('_',' '))+f' ({len(rows)})</summary>'+table(window,rows)+'</details>')
        for key in ('orders','coded_procedures','recorded_prescriptions'):
            parts.append('<details><summary>'+escape(key.replace('_',' '))+f' ({len(trajectory[key])})</summary>'+table(key,trajectory[key])+'</details>')
        page='<!doctype html><html lang="en"><meta charset="utf-8"><title>Private case timeline</title><style>body{font:15px/1.5 system-ui;color:#183047;margin:32px}details{padding:16px;border-top:1px solid #ccd8e3}summary{cursor:pointer;font-weight:600}.scroll{overflow:auto;max-height:70vh}table{border-collapse:collapse;font-size:12px}td,th{border:1px solid #d7e0e9;padding:8px;min-width:100px;vertical-align:top}th{background:#eaf0f6;position:sticky;top:0}a{color:#165c9c}</style><a href="../../review.private.html#'+c['id']+'">Back to cohort</a>'+''.join(parts)+'</html>'
        (p/'private/trajectory.html').write_text(page)
        (p/'private/trajectory.html').chmod(0o600)
    summary={'admissions':m['admissions'],'unique_patients':m['unique_patients'],
        'coverage_admissions':m['coverage_admissions'],'diagnostic_levels_unreviewed':dict(levels),
        'review_recommendations_unreviewed':dict(recommendations),'later_evidence_categories_unreviewed':dict(later),
        'clinical_validation':False,'fhir_imported':False}
    write(output/'summary.private.json',summary)
    document='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MIMIC ID cohort — private review</title><style>
body{font:16px/1.55 system-ui;background:#f3f6fa;color:#183047;margin:0}header,main{max-width:1100px;margin:auto;padding:24px}
header{background:#17334f;color:white;max-width:none;padding:28px max(24px,calc((100vw - 1100px)/2))}h1{margin:0}h2{font-size:21px}
article{background:white;border:1px solid #d7e0e9;border-radius:10px;margin:18px 0;padding:22px}small{font-size:13px;color:#5b6b7a;padding-left:10px}
details{border-top:1px solid #e0e7ee;padding:12px 0}summary{cursor:pointer;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px;max-height:65vh;overflow:auto;background:#f5f7f9;padding:16px}
.counts{font-size:13px;color:#52657a}a{color:#165c9c}select{font:inherit;padding:8px}label{font-weight:600}</style>
<header><h1>MIMIC ID cohort review</h1><p>43 admissions · 26 patients · admission +24 hours</p>
<strong>PRIVATE REVIEWER VIEW — includes hindsight and draft rubrics. Never give this page to the candidate.</strong></header><main>
<p>Screening labels are retrospective first-listed infection codes, not adjudicated diagnoses. Model annotations require clinical review.
Missing notes or reports are not normal findings. Later evidence stays separate from the fixed chart. No FHIR import or clinical scoring is claimed here.</p>
<p><a href="capability-review.private.html">Open the capability review, run totals and validation findings</a></p>
<label>Show <select id="filter"><option value="all">All cases</option><option value="early_late">Early microbiology sample, later result</option><option value="no_complaint">No recorded ED chief complaint</option><option value="specific_diagnosis">Specific diagnosis suggested</option><option value="syndrome_only">Syndrome only</option><option value="insufficient">Insufficient evidence</option><option value="review_failed">Technical review failure</option><option value="pending">Pending review</option></select></label>
'''+''.join(cards)+'''</main><script>document.getElementById('filter').addEventListener('change',e=>{document.querySelectorAll('article').forEach(a=>{const v=e.target.value;a.hidden=!(v==='all'||(v==='early_late'?a.dataset.lateMicro==='1':v==='no_complaint'?a.dataset.noComplaint==='1':a.dataset.level===v))})});</script></html>'''
    (output/'review.private.html').write_text(document)
    (output/'review.private.html').chmod(0o600)


def audit(output):
    output=Path(output);m=json.loads((output/'manifest.private.json').read_text())
    errors=[]; counts=Counter()
    for source in m['sources']:
        if sha(Path(source['path']))!=source['sha256']: errors.append('source_hash_mismatch')
    for c in m['cases']:
        p=output/c['id']
        for name,key in [('visible.json','visible_sha256'),('private/reference.json','reference_sha256'),('private/trajectory.json','trajectory_sha256')]:
            if sha(p/name)!=c[key]: errors.append(c['id']+':'+key)
        v=json.loads((p/'visible.json').read_text());strict=v['strict_24h_evidence']
        if 'microbiology_collection_records' in strict: errors.append(c['id']+':unverified_collection_rows_visible')
        if any(k in strict for k in ('discharge_codes','screen_matches','reference','trajectory')): errors.append(c['id']+':private_data_in_strict')
        for name in ('labs','icu_vitals','microbiology_results'):
            for row in strict[name]:
                if not 0<=row['observed_hour']<=row['available_hour']<=24: errors.append(c['id']+':cutoff_violation')
            counts[name]+=len(strict[name])
        for row in strict['medication_events']:
            if not 0<=row['administration_hour']<=row['documentation_hour']<=24: errors.append(c['id']+':medication_cutoff_violation')
        traj=json.loads((p/'private/trajectory.json').read_text())
        ref=json.loads((p/'private/reference.json').read_text())
        for kind in ('labs','microbiology'):
            for bucket,rows in traj[kind].items():
                classified=partition_timed(rows)
                if len(classified[bucket])!=len(rows): errors.append(c['id']+':timing_bucket_error')
        packet=reference_packet(ref,traj)
        for row in packet['trajectory']['labs']+packet['trajectory']['recorded_prescriptions']:
            original=resolve(traj,row['source_pointer'])
            if {k:v for k,v in row.items() if k!='source_pointer'}!=original: errors.append(c['id']+':source_pointer_mismatch')
        counts['cases']+=1
    report={'passed':not errors,'errors':errors,'checked':dict(counts),
            'source_files_checked':len(m['sources']),'clinical_validation':False,
            'note':'Checks temporal partition, prepared hashes and pointers; does not establish clinical diagnoses or historic source versions.'}
    write(output/'audit.private.json',report)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare');p.add_argument('workbench',type=Path);p.add_argument('output',type=Path)
    p=sub.add_parser('run');p.add_argument('output',type=Path);p.add_argument('--env-file',type=Path,default=ROOT/'.env')
    p=sub.add_parser('render');p.add_argument('output',type=Path)
    p=sub.add_parser('audit');p.add_argument('output',type=Path)
    a=parser.parse_args()
    result=prepare(a.workbench,a.output) if a.command=='prepare' else run(a.output,a.env_file) if a.command=='run' else audit(a.output) if a.command=='audit' else render(a.output)
    print(json.dumps(result,indent=2))
