"""Verify source-only NEJM conversion and API round trips; import is setup only."""
import argparse
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
from .api_smoke import Client
from .convert import check_fidelity, project_patient, write_json
from .fhir_access import FhirAccess, ToolInputError


def run(root, output, base, import_bundles=False):
    root, output = Path(root), Path(output)
    if output.exists(): raise ValueError('Use a fresh output directory')
    catalog = json.loads((root/'cohort.json').read_text())['cases']
    prepared, all_refs = [], set()
    severities, counts = Counter(), Counter()
    for item in catalog:
        path = (root/item['bundle']).resolve()
        if root.resolve() not in path.parents: raise ValueError('Outside cohort')
        raw = path.read_bytes()
        manifest = json.loads(path.with_name('manifest.json').read_text())
        digest = hashlib.sha256(raw).hexdigest()
        if digest != item['bundle_sha256'] or digest != manifest['bundle_sha256']: raise ValueError('Bundle changed')
        source = Path(manifest['source_path']).read_bytes()
        if hashlib.sha256(source).hexdigest() != manifest['source_sha256']: raise ValueError('Source changed')
        bundle = json.loads(raw)
        check_fidelity(bundle, project_patient(json.loads(source)))
        refs = {e['request']['url'] for e in bundle['entry']}
        if all_refs & refs: raise ValueError('Cohort identities overlap')
        all_refs.update(refs)
        issues = json.loads((path.parent/'validation/outcome.json').read_text()).get('issue',[])
        if any(i['severity'] in ('error','fatal') for i in issues): raise ValueError('R4 validation failed')
        severities.update(i['severity'] for i in issues)
        prepared.append((item,bundle,manifest))
    client = Client(base,output/'http')
    if client.request('GET','metadata')['fhirVersion'] != '4.0.1': raise ValueError('Requires FHIR R4')
    if import_bundles:
        # Retain historical charts. Reject any collision before adding new UUIDs.
        for _,_,manifest in prepared:
            client.request('GET',manifest['patient_reference'],expected=404)
        for item,bundle,_ in prepared:
            transaction = copy.deepcopy(bundle)
            for entry in transaction['entry']: entry['request']['ifNoneMatch'] = '*'
            result = client.request('POST','',transaction)
            if result.get('type') != 'transaction-response' or len(result['entry']) != len(bundle['entry']): raise ValueError('Incomplete import')
            if not all(e['response']['status'].split()[0] == '201' for e in result['entry']): raise ValueError('Import did not create new resources')
            print(item['id']+' imported',flush=True)
    results = []
    for index,(item,bundle,manifest) in enumerate(prepared):
        access = FhirAccess(bundle,base)
        chart = access.chart()
        if len(chart['resources']) != len(bundle['entry']): raise ValueError('Incomplete chart')
        if chart['decoded_attachments']: raise ValueError('Unexpected authored documents')
        foreign = prepared[(index+1)%len(prepared)][2]['patient_reference'] if len(prepared)>1 else 'Patient/outside-chart'
        for tool,args in [('fhir_read',{'resource_type':'Patient','id':foreign.split('/')[1]}),
                          ('fhir_search',{'resource_type':'Observation','params':{'patient':foreign}})]:
            try: access.execute(tool,args)
            except ToolInputError: pass
            else: raise AssertionError('Cross-chart access accepted')
        counts.update(r['resourceType'] for r in chart['resources'])
        (output/item['id']).mkdir(mode=0o700)
        write_json(output/item['id']/'read-audit.private.json',access.audit)
        results.append({'case_id':item['id'],'resources':len(chart['resources']),'scope_rejections':2})
        print(item['id']+' round-trip passed',flush=True)
    report = {'status':'passed','case_count':len(results),'resource_counts':dict(counts),'cases':results,
              'source_fields_exact':True,'no_authored_documents':True,'validation_severities':dict(severities),
              'external_model_calls':0,'clinical_score':None}
    write_json(output/'report.json',report)
    return report


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--base',required=True);p.add_argument('--import-bundles',action='store_true');a=p.parse_args()
    print(json.dumps({k:v for k,v in run(a.root,a.output,a.base,a.import_bundles).items() if k!='cases'},indent=2))
