"""Read-only scripted route probes. No hosted model, chart edits or clinical scores."""
import argparse
from dataclasses import replace
import json
import re
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.app import Workspace
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.trace_review import review_directory

# Each pair identifies a resource type and optional code. Expected membership
# is computed separately from the pinned public chart, never from search totals.
OBS = 'Observation'
ADMIN = 'MedicationAdministration'
ROUTES = {
    '078-small': [(OBS,None)],
    '073-targeted': [(OBS,'chief_complaint'),(OBS,'imaging'),(OBS,'labs')],
    '015-broad': [(OBS,None)],
    '015-targeted': [(OBS,'chief_complaint'),(OBS,'imaging')],
    '115-medicines': [(ADMIN,None)],
    '125-sparse': [(OBS,None),(ADMIN,None)],
    '126-focused': [(OBS,'triage'),(ADMIN,None)],
    '135-broad': [(OBS,None)],
    '147-handoff': [(t,None) for t in ('Patient','Encounter','Condition',OBS,'MedicationRequest','DocumentReference','DiagnosticReport')],
}


def page(text):
    if text.startswith('Search page '):
        return json.loads(text.splitlines()[0].removeprefix('Search page '))
    return json.loads(text)['fhir']


def rendered_refs(text):
    if text.startswith('Search page '):
        return set(re.findall(r'^\[([A-Za-z]+/[A-Za-z0-9.-]+)\]$', text, flags=re.MULTILINE))
    if not text.startswith('{'):
        return set()
    return {r['resourceType']+'/'+r['id'] for entry in page(text).get('entry',[])
            if (r := entry.get('resource')) and 'id' in r}


class Route:
    def __init__(self, patient, searches):
        self.patient = patient
        self.searches = list(searches)
        self.calls = 0
        self.complete_route = False
        self.seen_text = []

    def complete(self, payload, timeout):
        self.calls += 1
        self.seen_text = [m['content'] for m in payload['messages'] if m['role']=='tool']
        if 'tools' not in payload:
            return {'choices':[{'message':{'content':'Scripted route ended. No clinical assessment.'}}]}
        links = page(self.seen_text[-1]).get('link',[]) if self.seen_text else []
        url = next((x['url'] for x in links if x.get('relation')=='next'),None)
        if url:
            name,args = 'fhir_next_page',{'url':url}
        elif self.searches:
            kind,code = self.searches.pop(0)
            params = {'_id':self.patient.split('/')[1]} if kind=='Patient' else {'patient':self.patient}
            if code:
                params['code'] = code
            name,args = 'fhir_search',dict(resource_type=kind,params=dict(params,_count='10'))
        else:
            self.complete_route = True
            name,args = 'finish_retrieval',{}
        call = dict(id=f'probe-{self.calls}',type='function',function=dict(name=name,arguments=json.dumps(args)))
        return {'choices':[{'message':{'content':None,'tool_calls':[call]}}]}


def expected(access, searches):
    return {ref for ref,r in access.expected.items() for kind,code in searches
            if r['resourceType']==kind and (code is None or any(
                x.get('code')==code for x in r.get('code',{}).get('coding',[])))}


def probe(access, searches, profile, root, focus_searches=None):
    model = Route(access.patient_ref, searches)
    log = RunLog(root)
    result = ConsultationEngine(profile).run(access,ModelConfig(model='scripted'),
        'Exercise the configured chart searches. Return no clinical assessment.',log,model)
    audit = review_directory(log.directory)
    target = expected(access,searches)
    rendered = set().union(*(rendered_refs(text) for text in model.seen_text))
    events = [json.loads(line) for line in (log.directory/'trace.jsonl').read_text().splitlines()]
    # Also require an indexed result with a returned provider exchange. This
    # prevents counting an ID mentioned only in another record's reference.
    acknowledged = {a['action'] for a in audit['actions'] if a['evidence_in_request']}
    indexed = {r['reference'] for e in events if e['kind']=='tool_result' and e['action'] in acknowledged
               for r in e['resources']}
    seen = rendered & indexed & target
    # The two Patient 015 routes share the same clinical retrieval target.
    focus = expected(access, focus_searches or searches)
    errors = sum(a['outcome']!='success' for a in audit['actions'])
    return dict(status=result['status'], stop=result['stop_reason'], attempts=result['actions'],
                expected=len(target), seen=len(seen), focus=len(focus), focus_seen=len(seen & focus), unexpected=len(indexed-target), errors=errors,
                empty_pages=sum(a['outcome']=='success' and not a['retrieved_resources'] for a in audit['actions']),
                reached_finish=model.complete_route,
                peak_estimate=max((e['estimated_context'] for e in events if e['kind']=='model_request'),default=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cohort',type=Path,default=ROOT/'outputs/ehr-fhir-r4/v0.1-source-only/cohort.json')
    parser.add_argument('--fhir-base',default='http://127.0.0.1:8088/fhir')
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    workspace = Workspace(cohort=args.cohort,fhir_base=args.fhir_base)
    base = Profile.load(ROOT/'config/compact.json')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as output, tempfile.TemporaryDirectory() as root:
        for name, searches in ROUTES.items():
            identity = 'chart-'+name[:3]
            workspace.select_case(identity)
            for renderer in ('compact','raw_fhir'):
                metrics = probe(workspace.access(identity), searches, replace(base,renderer=renderer), root,
                                ROUTES['015-targeted'] if name=='015-broad' else None)
                row = dict(route=name, renderer=renderer, bundle_sha256=workspace.bundle_sha256, **metrics)
                print(json.dumps(row),file=output,flush=True)
                print(name,renderer,metrics,flush=True)


if __name__ == '__main__':
    main()
