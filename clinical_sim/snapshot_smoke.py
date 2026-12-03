"""Validate a prepared snapshot through an isolated local FHIR server and harness.

Import is explicit setup. A scripted model exercises the real runner without an
external API call; it does not test clinical reasoning or generate clinical scores.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from .agent import ModelConfig, RunLog, run_agent
from .api_smoke import Client
from .convert import write_json
from .fhir_access import FhirAccess, SEARCH_PARAMS, ToolInputError


def run(case_dir, output, base, import_bundle=False):
    case_dir, output = Path(case_dir), Path(output)
    if output.exists():
        raise ValueError('Use a fresh output directory')
    manifest = json.loads((case_dir/'manifest.json').read_text())
    raw = (case_dir/'bundle.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest['bundle_sha256']:
        raise ValueError('Bundle changed')
    validation = json.loads((case_dir/'validation/outcome.json').read_text())
    if any(i.get('severity') in ('error','fatal') for i in validation.get('issue', [])):
        raise ValueError('Snapshot has FHIR validation errors')
    bundle = json.loads(raw)
    client = Client(base, output/'http')
    status = client.request('GET','metadata')
    assert status['fhirVersion'] == '4.0.1'
    if import_bundle:
        patients = client.request('GET', 'Patient?_count=1')
        if patients.get('entry') or patients.get('total',0):
            raise ValueError('Import requires a fresh isolated server')
        transaction = client.request('POST', '', bundle)
        assert transaction['type'] == 'transaction-response'
        assert len(transaction['entry']) == len(bundle['entry'])
        assert all(e['response']['status'].split()[0] in ('200','201') for e in transaction['entry'])
    access = FhirAccess(bundle, base, snapshot_info=manifest)
    for ref in sorted(access.expected):
        typ, identity = ref.split('/')
        result = access.execute('fhir_read', {'resource_type':typ,'id':identity})
        assert result['http_status'] == 200
    chart = access.chart()
    assert {f"{r['resourceType']}/{r['id']}" for r in chart['resources']} == set(access.expected)
    assert len(chart['resources']) == len(access.expected)
    for name,args in [
        ('fhir_read',{'resource_type':'Patient','id':'outside-snapshot'}),
        ('fhir_search',{'resource_type':'Condition','params':{'patient':'Patient/outside-snapshot'}}),
        ('fhir_search',{'resource_type':'Condition','params':{'patient':access.patient_ref,'encounter':'Encounter/outside-snapshot'}}),
        ('fhir_next_page',{'url':base+'?_getpages=unissued'}),
    ]:
        try:
            access.execute(name,args)
        except ToolInputError:
            pass
        else:
            raise AssertionError('Out-of-scope operation was accepted')
    searches = []
    for typ in ('Encounter','Condition','Observation','MedicationRequest','MedicationAdministration','DocumentReference','DiagnosticReport'):
        if any(r.startswith(typ+'/') for r in access.expected):
            params = {'patient':access.patient_ref,'_count':'1'}
            if typ in ('Condition','Observation','MedicationRequest') and manifest.get('encounter_reference'):
                params['encounter'] = manifest['encounter_reference']
            searches.append({'resource_type':typ, 'params':params})

    class ScriptedModel:
        def __init__(self):
            self.requests = []
            self.steps = iter([('fhir_search',args) for args in searches] + [('finish_retrieval',{})])

        def complete(self, payload, timeout):
            self.requests.append(payload)
            if 'tools' not in payload:
                return {'choices':[{'finish_reason':'stop','message':{'role':'assistant',
                    'content':'Scripted interface test passed. No model reasoning or clinical assessment performed.'}}]}
            name, args = next(self.steps)
            return {'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
                'tool_calls':[{'id':f'call-{len(self.requests)}','type':'function',
                    'function':{'name':name,'arguments':json.dumps(args)}}]}}]}

    scripted = ScriptedModel()
    runner_access = FhirAccess(bundle,base,snapshot_info=manifest)
    log = RunLog(output/'scripted-runs')
    result = run_agent(runner_access, ModelConfig(api_key='synthetic-unused-key'),
                       'Test retrieval for a fixed chart summary; do not make a clinical assessment.',
                       log, model=scripted)
    assert result['status'] == 'completed', result
    assert result['actions'] == len(searches)
    search_call_ids = {c['id'] for m in scripted.requests[-1]['messages']
                       for c in m.get('tool_calls',[]) if c['function']['name']=='fhir_search'}
    delivered = [json.loads(m['content']) for m in scripted.requests[-1]['messages']
                 if m['role'] == 'tool' and m.get('tool_call_id') in search_call_ids]
    assert len(delivered) == len(searches)
    assert not any(x.get('tool_error') for x in delivered)
    runner_audit = [http for line in (log.directory/'trace.jsonl').read_text().splitlines()
                    for http in json.loads(line).get('http', [])]
    assert len(runner_audit) == len(searches)
    for call in runner_audit:
        assert call['status'] == 200 and call['body'].get('entry'), 'Expected nonempty search'
    write_json(output/'read-chart-audit.private.json',access.audit)
    report = {'status':'passed','base_url':base,'bundle_sha256':manifest['bundle_sha256'],
        'resource_counts':dict(Counter(r['resourceType'] for r in chart['resources'])),
        'all_resource_reads_match':True,'chart_resource_set_matches':True,
        'decoded_attachments':len(chart['decoded_attachments']), 'scope_rejections':4,
        'scripted_harness_result':result,'scripted_search_types':[x['resource_type'] for x in searches],
        'external_model_calls':0,'clinical_score':None,
        'validation_severities':dict(Counter(i['severity'] for i in validation.get('issue',[]))),
        'scope':'Local format/API/harness compatibility only; fixed chart snapshot',
        'temporal_policy':manifest.get('temporal_policy')}
    write_json(output/'report.json',report)
    return report


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('case_dir',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--base',required=True)
    p.add_argument('--import-bundle',action='store_true')
    a=p.parse_args()
    print(json.dumps(run(a.case_dir,a.output,a.base,a.import_bundle),indent=2))
