"""Project source NEJM case fields into FHIR without authoring clinical documents.

The supplied case JSON is the source, not a claim of verbatim article extraction.
Answer-bearing fields remain private. Missing units/times are never inferred.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import uuid

VERSION = 'nejm-fhir-r4/0.3-original-data'
EXT = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/'
CODE = 'https://clinical-agent-sim.invalid/fhir/CodeSystem/nejm-source-section'
LABELS = {'chief_complaint':'Chief complaint','demographics':'Demographics','history':'History',
          'exam':'Examination','labs':'Laboratory results','imaging':'Imaging source data','other_data':'Other source data'}


def select(row, keys):
    return {key:row[key] for key in keys if key in row}


def project_patient(raw):
    """Explicit allowlist, preserving original values and missing-field distinctions."""
    if not isinstance(raw.get('demographics'),dict): raise ValueError('Expected source demographics')
    patient={'demographics':select(raw['demographics'],('age','age_unit','sex','setting','occupation','lived_in'))}
    if 'chief_complaint' in raw: patient['chief_complaint']=raw['chief_complaint']
    for section, keys in (
        ('history',('category','content')),('exam',('system','finding','content')),
        ('labs',('name','value','unit','reference_range','flag')),
        ('imaging',('modality','region','description','interpretation')),('other_data',('content',))):
        patient[section]=[]
        for row in raw.get(section,[]):
            if isinstance(row,dict): patient[section].append(select(row,keys))
            elif isinstance(row,str) and section in ('imaging','other_data'): patient[section].append(row)
            else: raise ValueError('Unexpected source row shape')
    return patient


def source_fields(patient):
    yield '/demographics', patient['demographics'], 'demographics'
    if 'chief_complaint' in patient: yield '/chief_complaint',patient['chief_complaint'],'chief_complaint'
    for section in ('history','exam','labs','imaging','other_data'):
        for i,row in enumerate(patient[section]): yield f'/{section}/{i}',row,section


def source_extensions(pointer, row):
    return [{'url':EXT+'source-pointer','valueString':pointer},
            {'url':EXT+'source-row','valueString':json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))}]


def recorded_value(value, unit=None):
    if value is None or value=='':
        return {'dataAbsentReason':{'text':'Not recorded' if value is None else 'Empty source field'}}
    if isinstance(value,bool): return {'valueBoolean':value}
    if isinstance(value,(int,float)):
        result={'valueQuantity':{'value':value}}
        if unit: result['valueQuantity']['unit']=unit
        return result
    if isinstance(value,str): return {'valueString':value}
    raise ValueError('Unsupported source value; do not coerce silently')


def make_bundle(patient):
    entries,ledger=[],[]
    patient_id=str(uuid.uuid4());patient_ref='Patient/'+patient_id
    for pointer,row,section in source_fields(patient):
        resource={'resourceType':'Patient','id':patient_id} if section=='demographics' else {
            'resourceType':'Observation','id':str(uuid.uuid4()),'status':'unknown',
            'subject':{'reference':patient_ref},
            'category':[{'coding':[{'system':'http://terminology.hl7.org/CodeSystem/observation-category',
                                   'code':'laboratory' if section=='labs' else 'survey'}]}],
            'code':{'coding':[{'system':CODE,'code':section}],'text':LABELS[section]}}
        resource['extension']=source_extensions(pointer,row)
        if section=='labs':
            if not isinstance(row.get('name'),str) or not row['name'].strip(): raise ValueError('Lab name must be reported')
            resource['code']['text']=row['name']
            resource.update(recorded_value(row.get('value'),row.get('unit')))
            if row.get('unit') and 'valueQuantity' not in resource:
                resource['extension'].append({'url':EXT+'source-unit','valueString':row['unit']})
            if row.get('reference_range'): resource['referenceRange']=[{'text':str(row['reference_range'])}]
            if row.get('flag'): resource['interpretation']=[{'text':str(row['flag'])}]
        elif section!='demographics':
            if isinstance(row,dict):
                if row: resource['component']=[{'code':{'text':key},**recorded_value(value)} for key,value in row.items()]
                else: resource['dataAbsentReason']={'text':'Empty source record'}
            else: resource.update(recorded_value(row))
        ref=f"{resource['resourceType']}/{resource['id']}"
        entries.append({'fullUrl':'https://clinical-agent-sim.invalid/fhir/'+ref,'resource':resource,'request':{'method':'PUT','url':ref}})
        ledger.append({'resource':ref,'patient_projection_pointer':pointer})
    return {'resourceType':'Bundle','type':'transaction','entry':entries},ledger,patient_ref


def check_fidelity(bundle, patient):
    resources=[e['resource'] for e in bundle['entry']]
    expected,_,_=make_bundle(patient)
    def pointer(r): return next(e['valueString'] for e in r['extension'] if e['url']==EXT+'source-pointer')
    def clinical(r): return {k:v for k,v in r.items() if k not in ('id','meta','subject')}
    expected_by_pointer={pointer(e['resource']):clinical(e['resource']) for e in expected['entry']}
    actual={pointer(r):clinical(r) for r in resources}
    if len(actual)!=len(resources) or actual!=expected_by_pointer: raise ValueError('FHIR fields differ from source-only projection')
    ids={f"{r['resourceType']}/{r['id']}" for r in resources}
    patients={f"Patient/{r['id']}" for r in resources if r['resourceType']=='Patient'}
    if len(ids)!=len(resources) or len(patients)!=1: raise ValueError('Invalid resource identities')
    for r in resources:
        if r['resourceType']!='Patient' and r.get('subject',{}).get('reference') not in patients: raise ValueError('Unresolved subject reference')
    return {'source_fields_exact':True,'no_authored_documents':True,'subject_references_resolve':True,
            'resource_counts':dict(Counter(r['resourceType'] for r in resources))}


def write_json(path, value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n')


def convert(source, output):
    source,output=Path(source),Path(output)
    if output.exists(): raise ValueError('Choose a new versioned output directory; existing output is immutable')
    raw_bytes=source.read_bytes();raw=json.loads(raw_bytes)
    patient=project_patient(raw);bundle,ledger,patient_ref=make_bundle(patient);checks=check_fidelity(bundle,patient)
    output.mkdir(parents=True,mode=0o700);(output/'private').mkdir(mode=0o700)
    write_json(output/'bundle.json',bundle)
    write_json(output/'private/patient-projection.json',patient)
    write_json(output/'private/reference.json',{'final_diagnosis':raw.get('final_diagnosis')})
    write_json(output/'private/conversion-ledger.json',ledger)
    manifest={'converter':VERSION,'fhir_version':'4.0.1','source_path':str(source),
        'source_sha256':hashlib.sha256(raw_bytes).hexdigest(),'source_case_id':raw.get('case_id'),
        'patient_reference':patient_ref,'bundle_sha256':hashlib.sha256((output/'bundle.json').read_bytes()).hexdigest(),
        'checks':checks,'clinical_review':'pending','fhir_validation':'pending',
        'documentation_policy':'Supplied NEJM case JSON fields only; not original EHR notes or a verified verbatim article transcription. No authored documents or reports.',
        'task_policy':'Full supplied presentation evidence; answer-bearing source fields remain private. Missing units and dates remain unknown.',
        'mapping_notes':['No LLM enrichment or generated clinical narrative','No default age units, inferred dates, clinical statuses, encounters or orders',
                         'Clinical fields and source strings preserved exactly; labels and resource IDs are structural metadata']}
    write_json(output/'manifest.json',manifest)
    if source.read_bytes()!=raw_bytes: raise ValueError('Source changed during conversion')
    return {'output':str(output),'patient_reference':patient_ref,**checks}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();print(json.dumps(convert(args.source,args.output),indent=2))

if __name__=='__main__': main()
