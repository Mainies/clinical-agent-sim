"""Register existing source-only charts in one EMR without changing FHIR evidence."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from .convert import write_json


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def consolidate(output, cohorts=(), bundles=()):
    output = Path(output).resolve()
    if output.exists(): raise ValueError('Use a new versioned output directory')
    inputs = []
    for cohort in cohorts:
        cohort = Path(cohort).resolve()
        for item in json.loads(cohort.read_text())['cases']:
            path = (cohort.parent/item['bundle']).resolve()
            if cohort.parent not in path.parents: raise ValueError('Outside source cohort')
            inputs.append((path,item['bundle_sha256']))
    for path in bundles:
        path = Path(path).resolve()
        inputs.append((path,json.loads(path.with_name('manifest.json').read_text())['bundle_sha256']))
    if not inputs: raise ValueError('No charts supplied')
    prepared, refs, counts = [], set(), Counter()
    for path,digest in inputs:
        if output == path.parent or path.parent in output.parents:
            raise ValueError('Output must be separate from source artifacts')
        manifest = json.loads(path.with_name('manifest.json').read_text())
        if sha(path) != digest or digest != manifest['bundle_sha256']:
            raise ValueError('Source bundle changed')
        outcome = path.parent/'validation/outcome.json'
        if any(i['severity'] in ('error','fatal') for i in json.loads(outcome.read_text()).get('issue',[])):
            raise ValueError('Source chart has FHIR validation errors')
        bundle = json.loads(path.read_bytes())
        resources = [e['resource'] for e in bundle['entry']]
        identities = {f"{r['resourceType']}/{r['id']}" for r in resources}
        if len(identities) != len(resources) or refs & identities:
            raise ValueError('Overlapping resource identities require explicit reconciliation')
        refs.update(identities)
        counts.update(r['resourceType'] for r in resources)
        prepared.append((path,digest,manifest,outcome))
    output.parent.mkdir(parents=True,exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.emr-registration-',dir=output.parent))
    try:
        cases, ledger = [], []
        for index,(path,digest,manifest,outcome) in enumerate(prepared,1):
            identity = f'chart-{index:03d}'
            destination = staging/identity
            (destination/'validation').mkdir(parents=True)
            shutil.copyfile(path,destination/'bundle.json')
            shutil.copyfile(path.with_name('manifest.json'),destination/'manifest.json')
            shutil.copyfile(outcome,destination/'validation/outcome.json')
            cases.append({'id':identity,'label':f'Patient {index:03d}',
                          'bundle':identity+'/bundle.json','bundle_sha256':digest})
            ledger.append({'chart_id':identity,'source_bundle':str(path),'bundle_sha256':digest,
                           'patient_reference':manifest['patient_reference']})
        if any(sha(path)!=digest for path,digest,_,_ in prepared): raise ValueError('Source changed during registration')
        write_json(staging/'cohort.json',{'cases':cases})
        (staging/'private').mkdir(mode=0o700)
        write_json(staging/'private/registration.json',ledger)
        write_json(staging/'manifest.json',{'schema_version':'emr-registration/1.0',
            'chart_count':len(cases),'resource_counts':dict(counts),'clinical_content_changed':False,
            'policy':'One patient list and FHIR endpoint. Source evidence boundaries remain per chart. Display labels are local aliases, not clinical names or MRNs.'})
        if output.exists(): raise ValueError('Output appeared during registration')
        staging.rename(output)
    finally:
        if staging.exists(): shutil.rmtree(staging)
    return {'charts':len(prepared),'resource_counts':dict(counts),'output':str(output)}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--cohort',action='append',default=[],type=Path)
    p.add_argument('--bundle',action='append',default=[],type=Path)
    a=p.parse_args()
    print(json.dumps(consolidate(a.output,a.cohort,a.bundle),indent=2))
