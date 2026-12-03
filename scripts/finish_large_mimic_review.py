"""Finish one never-attempted private review using shorter pointer-label keys.

No clinical data is dropped. Overall original call budget still applies.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts import screen_mimic_id as screen
from scripts.continue_mimic_screen import mark_rows,load_stage,inspect_response,LABEL_PROMPT


def run(root,identity,env_file):
    root=Path(root);manifest=json.loads((root/'manifest.private.json').read_text())
    continuation=json.loads((root/'continuation.private.json').read_text())
    if continuation['status']!='finished': raise ValueError('Wait for the ongoing batch')
    if identity not in {c['id'] for c in manifest['cases']}: raise ValueError('Unknown case')
    p=root/identity;d=p/'private'
    if (d/'review.request.json').exists(): raise ValueError('Refuse to retry an attempted request')
    attempts=len(list(root.glob('case-*/private/*.request.json')))
    if attempts>=manifest['max_model_calls']: raise ValueError('Original budget exhausted')
    blind,ba=load_stage(d,'blind')
    packet={'blind_review':blind,'blind_review_validation':ba,
        'visible_evidence':json.loads((p/'visible.json').read_text()),
        **screen.reference_packet(json.loads((d/'reference.json').read_text()),json.loads((d/'trajectory.json').read_text()))}
    def short_labels(v):
        if isinstance(v,dict): return {('_p' if k=='_evidence_pointer' else k):short_labels(x) for k,x in v.items()}
        if isinstance(v,list): return [short_labels(x) for x in v]
        return v
    labelled=short_labels(mark_rows(packet))
    content=json.dumps(labelled,ensure_ascii=False,separators=(',',':'))
    if len(content.encode())>400000: raise ValueError('Input still exceeds explicit budget')
    model=screen.ChatModel(screen.ModelConfig(api_key=screen.read_key(Path(env_file))))
    prompt=screen.REFERENCE+LABEL_PROMPT.replace('_evidence_pointer','_p')
    req=model.prepare({'model':model.config.model,'max_completion_tokens':3072,'reasoning_effort':'none',
        'messages':[{'role':'system','content':prompt},{'role':'user','content':content}]})
    log={'case':identity,'prior_total_attempts':attempts,'overall_max':manifest['max_model_calls'],
         'no_retry':True,'transformation':'Renamed only generated _evidence_pointer keys to _p; all clinical values and order retained.',
         'input_bytes':len(content.encode()),'status':'attempting','script_sha256':screen.sha(Path(__file__))}
    screen.write(root/'compact-review.private.json',log);screen.write(d/'review.request.json',req)
    try:
        response=model.complete(req,timeout=150)
    except Exception as error:
        log.update(status='transport_failure',type=type(error).__name__)
        screen.write(root/'compact-review.private.json',log)
        raise
    screen.write(d/'review.response.json',response)
    review,ra=inspect_response(response,labelled,'review')
    screen.write(d/'review-log.json',{'clinical_validation':False,'blind':blind,'blind_audit':ba,
        'retrospective_review':review,'retrospective_audit':ra,'status':'unreviewed_annotations_with_explicit_validation_status'})
    log.update(status='finished',validation=ra['status'],usage=response.get('usage'))
    screen.write(root/'compact-review.private.json',log)
    return log


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);p.add_argument('case');p.add_argument('--env-file',type=Path,default=ROOT/'.env')
    a=p.parse_args();print(json.dumps(run(a.root,a.case,a.env_file),indent=2))
