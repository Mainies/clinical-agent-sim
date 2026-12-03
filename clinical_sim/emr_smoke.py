"""Import missing charts into one local FHIR endpoint and check every chart."""
import argparse
from collections import Counter
import copy
import json
from pathlib import Path
from .api_smoke import Client
from .app import Workspace
from .consolidate import sha
from .convert import write_json
from .fhir_access import ToolInputError


def run(root, output, base, import_missing=False):
    root,output=Path(root),Path(output)
    if output.exists(): raise ValueError('Use a fresh report directory')
    w=Workspace(cohort=root/'cohort.json',fhir_base=base)
    registration=json.loads((root/'private/registration.json').read_text())
    sources={r['chart_id']:r for r in registration}
    # Preflight all artifacts before changing the server.
    for identity,item in w.catalog.items():
        source=sources[identity]
        if sha(item['path'])!=item['sha256'] or sha(source['source_bundle'])!=item['sha256']:
            raise ValueError('Source chart changed')
        if item['path'].read_bytes()!=Path(source['source_bundle']).read_bytes():
            raise ValueError('Clinical bytes changed during registration')
        issues=json.loads((item['path'].parent/'validation/outcome.json').read_text()).get('issue',[])
        if any(i['severity'] in ('error','fatal') for i in issues): raise ValueError('Invalid FHIR source')
    client=Client(base,output/'http')
    if client.request('GET','metadata')['fhirVersion']!='4.0.1': raise ValueError('Requires FHIR R4')
    missing=[]
    for identity in w.catalog:
        w.select_case(identity)
        found=client.request('GET','Patient?_id='+w.patient.split('/')[1])
        if found.get('entry'):
            w.access(identity).chart() # Reject changed or incomplete existing charts before any writes.
        else: missing.append(identity)
    if missing and not import_missing: raise ValueError('Some charts are not loaded')
    for identity in missing:
        w.select_case(identity)
        transaction=copy.deepcopy(w.bundle)
        for entry in transaction['entry']: entry['request']['ifNoneMatch']='*'
        response=client.request('POST','',transaction)
        if response.get('type')!='transaction-response' or len(response['entry'])!=len(transaction['entry']):
            raise ValueError('Incomplete import')
        if not all(e['response']['status'].split()[0]=='201' for e in response['entry']):
            raise ValueError('Import did not create new resources')
        print(identity+' imported',flush=True)
    counts,results=Counter(),[]
    identities=list(w.catalog)
    for index,identity in enumerate(identities):
        w.select_case(identity)
        access=w.access(identity)
        chart=access.chart()
        if len(chart['resources'])!=len(w.bundle['entry']): raise ValueError('Incomplete chart')
        foreign=sources[identities[(index+1)%len(identities)]]['patient_reference']
        for tool,args in [('fhir_read',{'resource_type':'Patient','id':foreign.split('/')[1]}),
                          ('fhir_search',{'resource_type':'Observation','params':{'patient':foreign}})]:
            try: access.execute(tool,args)
            except ToolInputError: pass
            else: raise AssertionError('Cross-chart request accepted')
        counts.update(r['resourceType'] for r in chart['resources'])
        (output/identity).mkdir()
        write_json(output/identity/'read-audit.private.json',access.audit)
        results.append({'chart_id':identity,'resources':len(chart['resources']),'scope_rejections':2})
        print(identity+' passed',flush=True)
    report={'status':'passed','chart_count':len(results),'new_charts_imported':len(missing),
            'resource_counts':dict(counts),'source_bundle_bytes_unchanged':True,
            'shared_fhir_endpoint':base,'external_model_calls':0,'clinical_score':None,'charts':results}
    write_json(output/'report.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--base',required=True);p.add_argument('--import-missing',action='store_true');a=p.parse_args()
    print(json.dumps({k:v for k,v in run(a.root,a.output,a.base,a.import_missing).items() if k!='charts'},indent=2))
