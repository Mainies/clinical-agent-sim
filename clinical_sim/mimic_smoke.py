"""Import and round-trip a frozen MIMIC cohort on a dedicated loopback server."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from .mimic import EXT, sha, convert
from .convert import write_json
from .snapshot import read_publication, validation_binding
from .api_smoke import Client
from .fhir_access import FhirAccess, ToolInputError


def check_projection(case):
    provenance=json.loads((case/'private/projection.json').read_text())
    source=Path(provenance['source'])
    if provenance['source']=='private/visible.json': source=case/source
    if sha(source)!=provenance['sha256']: raise ValueError('Source changed')
    visible=json.loads(source.read_text())
    bundle=json.loads((case/'bundle.json').read_text())
    rebuilt,ledger,_,_=convert(visible,case.name)
    if bundle!=rebuilt or ledger!=provenance['ledger']: raise ValueError('Projection differs from converter')
    resources={e['request']['url']:e['resource'] for e in bundle['entry']}
    expected={'/strict_24h_evidence/case'}
    for section in ('labs','icu_vitals','microbiology_results','medication_events'):
        expected.update(f'/strict_24h_evidence/{section}/{i}' for i in range(len(visible['strict_24h_evidence'][section])))
    for section in ('triage','ed_vitals_charttime_only','home_medications_charttime_only','ed_phase_labs_available_by_cutoff'):
        expected.update(f'/supplementary_context/{section}/{i}' for i in range(len(visible['supplementary_context'][section])))
    if {item['pointer'] for item in ledger}!=expected or len(ledger)!=len(expected): raise ValueError('Source rows omitted or duplicated')
    if any(r['resourceType'] in ('DocumentReference','Composition','DiagnosticReport') for r in resources.values()): raise ValueError('Generated documents are not allowed for the table-only MIMIC source')
    for mapping in ledger:
        value=visible
        for part in mapping['pointer'].strip('/').split('/'):
            value=value[int(part)] if isinstance(value,list) else value[part]
        extensions=resources[mapping['resource']]['extension']
        original=json.loads(next(e['valueString'] for e in extensions if e['url']==EXT+'source-row'))
        if original!=value: raise ValueError('Source row changed')
    return len(ledger)


def read_pinned(path, item):
    if sha(path) != item['bundle_sha256']:
        raise ValueError('Bundle changed')
    return json.loads(path.read_text())


def check_calendar_search(access):
    """Check native R4 event filters against the published snapshot, across pages.

    Legacy relative-only charts have no calendar search contract. The first
    probe excludes any pre-admission ED results and proxy-only triage records.
    The second must return no results, detecting silently ignored filters.
    """
    visits = [r for r in access.expected.values() if r['resourceType'] == 'Encounter'
              and any(e['url'] == EXT+'clock-basis' for e in r.get('extension', []))]
    if not visits:
        return 0
    visit, = visits
    start = datetime.fromisoformat(visit['period']['start'])
    checks = 0
    for kind, param in [('Observation', 'date'), ('MedicationAdministration', 'effective-time')]:
        records = [r for r in access.expected.values() if r['resourceType'] == kind]
        if not records:
            continue
        for threshold in (start, start + timedelta(days=2)):
            expected = {r['id'] for r in records if r.get('effectiveDateTime')
                        and datetime.fromisoformat(r['effectiveDateTime']) >= threshold}
            params = {'patient': access.patient_ref, param: 'ge'+threshold.isoformat(), '_count': '10'}
            page = access.execute('fhir_search', {'resource_type': kind, 'params': params})
            seen = set()
            followed = set()
            while True:
                if page['http_status'] != 200:
                    raise ValueError(f'FHIR {kind}.{param} search failed')
                for item in page['fhir'].get('entry', []):
                    resource = item['resource']
                    if resource['resourceType'] == 'OperationOutcome':
                        continue
                    if resource['id'] in seen:
                        raise ValueError('Duplicate calendar search result across pages')
                    seen.add(resource['id'])
                link = next((x['url'] for x in page['fhir'].get('link', []) if x['relation']=='next'), None)
                if not link:
                    break
                if link in followed or len(followed) > len(records):
                    raise ValueError('Unexpected calendar search pagination')
                followed.add(link)
                page = access.execute('fhir_next_page', {'url': link})
            if seen != expected:
                raise ValueError(f'FHIR {kind}.{param} search differs from the snapshot')
            checks += 1
    return checks


def run(root,output,base,import_bundles=False):
    root,output=Path(root),Path(output)
    if output.exists(): raise ValueError('Use a fresh output directory')
    catalog=json.loads((root/'cohort.json').read_text())['cases']
    counts=Counter();severities=Counter();prepared=[];rows=0
    # Verify the entire artifact before any server mutation.
    for item in catalog:
        path=(root/item['bundle']).resolve()
        if root.resolve() not in path.parents: raise ValueError('Outside cohort')
        _, digest, manifest, _ = read_publication(path, entry=item)
        validation_binding(path, digest)
        issues=json.loads((path.parent/'validation/outcome.json').read_text())['issue']
        severities.update(i['severity'] for i in issues)
        rows+=check_projection(path.parent)
        prepared.append((item,path,manifest))
    client=Client(base,output/'http')
    if client.request('GET','metadata')['fhirVersion']!='4.0.1': raise ValueError('Requires FHIR R4')
    if import_bundles:
        patients=client.request('GET','Patient?_count=1')
        if patients.get('entry') or patients.get('total',0): raise ValueError('Import requires an empty dedicated server')
        for item,path,_ in prepared:
            bundle=read_pinned(path,item)
            response=client.request('POST','',bundle)
            if response.get('type')!='transaction-response' or len(response['entry'])!=len(bundle['entry']): raise ValueError('Incomplete import')
            if not all(e['response']['status'].split()[0] in ('200','201') for e in response['entry']): raise ValueError('Import failed')
            print(item['id']+' imported',flush=True)
    results=[]
    for index,(item,path,manifest) in enumerate(prepared):
        bundle=read_pinned(path,item)
        access=FhirAccess(bundle,base,snapshot_info=manifest)
        calendar_checks = check_calendar_search(access)
        chart=access.chart() # checks every returned source field and complete resource identity set
        if len(chart['resources'])!=len(bundle['entry']): raise ValueError('Incomplete chart')
        foreign=(prepared[(index+1)%len(prepared)][2]['patient_reference'] if len(prepared)>1
                 else 'Patient/00000000-0000-4000-8000-000000000000')
        for tool,args in [('fhir_read',{'resource_type':'Patient','id':foreign.split('/')[1]}),
                          ('fhir_search',{'resource_type':'Observation','params':{'patient':foreign}})]:
            try: access.execute(tool,args)
            except ToolInputError: pass
            else: raise AssertionError('Cross-admission access accepted')
        counts.update(r['resourceType'] for r in chart['resources'])
        (output/item['id']).mkdir(mode=0o700)
        write_json(output/item['id']/'read-audit.private.json',access.audit)
        results.append({'case_id':item['id'],'bundle_sha256':manifest['bundle_sha256'],'resources':len(chart['resources']),'http_requests':len(access.audit),'scope_rejections':2,'calendar_search_checks':calendar_checks})
        print(item['id']+' round-trip passed',flush=True)
    report={'status':'passed','cases':results,'case_count':len(results),'resource_counts':dict(counts),
            'source_rows_exact':rows,'validation_severities':dict(severities),'external_model_calls':0,'clinical_score':None}
    write_json(output/'report.json',report)
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--base',required=True);p.add_argument('--import-bundles',action='store_true');a=p.parse_args()
    report=run(a.root,a.output,a.base,a.import_bundles)
    print(json.dumps({k:v for k,v in report.items() if k!='cases'},indent=2))
