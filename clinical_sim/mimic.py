"""Lossless clinical-row projection of frozen MIMIC demo packets to base FHIR R4.

Only visible.json is converted. Retrospective references are never opened here.
Legacy packets remain relative-only. New packets also preserve supplied study clocks.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import uuid

from . import clinical_time as clocks
from .convert import write_json

# Versioned identities keep historical runs and previous imports intact.
NS=uuid.UUID('28d9ea52-352e-4d91-a1f8-75a2c184fa13')
EXT='https://clinical-agent-sim.invalid/fhir/StructureDefinition/'
CODE='https://clinical-agent-sim.invalid/fhir/CodeSystem/'


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def identity(case,kind): return str(uuid.uuid5(NS,case+':'+kind))
def text_json(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def number(value):
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (ValueError,TypeError): return None


def extensions(pointer,row,assurance):
    result=[{'url':EXT+'source-pointer','valueString':pointer},
            {'url':EXT+'source-row','valueString':text_json(row)},
            {'url':EXT+'time-assurance','valueString':assurance}]
    for key,name in [('observed_hour','observed-hour'),('available_hour','available-hour'),
                     ('administration_hour','observed-hour'),('documentation_hour','available-hour'),
                     ('chart_hour','observed-hour'),('arrival_hour','observed-hour')]:
        if row.get(key) is not None:
            result.append({'url':EXT+name,'valueDecimal':row[key]})
    return result


def clock_basis():
    return {'url': EXT + 'clock-basis', 'valueCode': clocks.CLOCK_BASIS}


def calendar_fields(resource, row, admission):
    """Project validated wall clocks only where the FHIR field has the same meaning."""
    event_key = next(k for k in ('observed_hour', 'administration_hour', 'arrival_hour', 'chart_hour')
                     if k in row)
    event = row['event_clock']
    clocks.check_offset(admission, event, row[event_key])
    resource['extension'].append(clock_basis())
    if event_key in ('observed_hour', 'administration_hour'):
        storage_key = 'available_hour' if event_key == 'observed_hour' else 'documentation_hour'
        stored = row['stored_clock']
        clocks.check_offset(admission, stored, row[storage_key])
        assurance = next(e for e in resource['extension'] if e['url'] == EXT + 'time-assurance')
        assurance['valueString'] = (
            'Source event and storage clocks meet the cutoff. Storage approximates availability. '
            'Later edits may be present.'
        )
        resource['extension'].append({'url': EXT + 'stored-clock', 'valueDateTime': clocks.coordinate(stored)})
    # ED arrival is a proxy for triage and the history chart time does not
    # establish when a home medication was taken or first asserted.
    if event_key == 'arrival_hour' or resource['resourceType'] == 'MedicationStatement':
        return
    resource.pop('effectivePeriod', None)
    resource['effectiveDateTime'] = clocks.coordinate(event)


def convert(visible,case_id):
    strict=visible['strict_24h_evidence'];supp=visible['supplementary_context']
    if strict['cutoff_hours_after_hospital_admission']!=24: raise ValueError('Expected 24h packet')
    patient='Patient/'+identity(case_id,'patient');encounter='Encounter/'+identity(case_id,'encounter')
    calendar = strict['case'].get('admission_clock')
    admission = clocks.parse(calendar) if calendar is not None else None
    duplicates = Counter()
    resources=[];ledger=[]

    def event_identity(resource, legacy_key, pointer):
        _, domain, section, index = pointer.split('/')
        row = visible[domain][section][int(index)]
        if admission is None:
            if 'event_clock' in row or 'stored_clock' in row:
                raise ValueError('Calendar events require an admission clock')
            return legacy_key
        calendar_fields(resource, row, admission)
        # Identical source projections preserve multiplicity without implying order.
        digest = hashlib.sha256(text_json(row).encode()).hexdigest()
        token = f'{section}:{digest}'
        key = f'{token}:{duplicates[token]}'
        duplicates[token] += 1
        return key

    def add(resource,key,pointer=None):
        if pointer and resource['resourceType'] != 'Patient':
            key = event_identity(resource, key, pointer)
        resource['id']=identity(case_id,key);resources.append(resource)
        if pointer: ledger.append({'resource':resource['resourceType']+'/'+resource['id'],'pointer':pointer})
        return resource
    add({'resourceType':'Patient','gender':{'M':'male','F':'female'}.get(strict['case'].get('gender'),'unknown'),
         'extension':extensions('/strict_24h_evidence/case',strict['case'],'Admission demographics')},
        'patient','/strict_24h_evidence/case')
    visit=add({'resourceType':'Encounter','status':'unknown',
         'class':{'system':CODE+'encounter-class','code':'hospital-admission','display':'Hospital admission'},
         'type':[{'text':strict['case'].get('admission_type') or 'Admission type not recorded'}],
         'subject':{'reference':patient},
         'extension':[{'url':EXT+'cutoff-hour','valueDecimal':24}]},'encounter')
    if admission is not None:
        visit['period'] = {'start': clocks.coordinate(calendar)}
        visit['extension'].append(clock_basis())
    def observation(row,pointer,key,category='laboratory',assurance='Observed and documented by admission +24h'):
        label=row.get('label') or row.get('itemid') or 'Unlabelled result'
        r={'resourceType':'Observation','status':'unknown','category':[{'coding':[{
            'system':'http://terminology.hl7.org/CodeSystem/observation-category','code':category}]}],
            'code':{'text':label},'subject':{'reference':patient},'encounter':{'reference':encounter},
            'extension':extensions(pointer,row,assurance)}
        if row.get('itemid'): r['code']['coding']=[{'system':CODE+('mimic-icu-item' if category=='vital-signs' else 'mimic-lab-item'),'code':str(row['itemid']),'display':label}]
        numeric=number(row.get('valuenum',row.get('value')))
        # Preserve comparators and semiquantitative/text results (e.g. '<5', '1+')
        # rather than displaying only their source numeric surrogate.
        if row.get('value') is not None and str(row['value']).strip() and number(row['value']) is None:
            r['valueString']=str(row['value'])
        elif numeric is not None:
            r['valueQuantity']={'value':numeric}
            if row.get('unit'): r['valueQuantity']['unit']=row['unit']
        elif row.get('value') is not None and str(row['value']).strip(): r['valueString']=str(row['value'])
        else: r['dataAbsentReason']={'coding':[{'system':'http://terminology.hl7.org/CodeSystem/data-absent-reason','code':'unknown'}]}
        notes=[]
        if row.get('comments'): notes.append({'text':row['comments']})
        if row.get('flag'): notes.append({'text':'Source flag: '+row['flag']})
        if any(row.get(k) is not None for k in ('ref_range_lower','ref_range_upper')):
            bounds=[row[k] if row.get(k) is not None else '[not reported]' for k in ('ref_range_lower','ref_range_upper')]
            r['referenceRange']=[{'text':f"Source reference range: {bounds[0]} to {bounds[1]} {row.get('unit') or ''}"}]
        if notes: r['note']=notes
        return add(r,key,pointer)
    for section,category in [('labs','laboratory'),('icu_vitals','vital-signs')]:
        for i,row in enumerate(strict[section]):
            if not 0<=row['observed_hour']<=row['available_hour']<=24: raise ValueError('Strict cutoff violation')
            observation(row,f'/strict_24h_evidence/{section}/{i}',f'{section}-{i}',category)
    for i,row in enumerate(strict['microbiology_results']):
        if not 0<=row['observed_hour']<=row['available_hour']<=24: raise ValueError('Micro cutoff violation')
        values=[f'{k}: {row[k]}' for k in ('org_name','ab_name','interpretation','quantity','comments') if row.get(k)]
        projected={**row,'label':f"{row.get('test_name') or 'Microbiology'} — {row.get('spec_type_desc') or 'Specimen not recorded'}",'value':'\n'.join(values) or None}
        r=observation(projected,f'/strict_24h_evidence/microbiology_results/{i}',f'micro-{i}')
        original = next(e for e in r['extension'] if e['url'] == EXT+'source-row')
        original['valueString'] = text_json(row)
    for i,row in enumerate(strict['medication_events']):
        if not 0<=row['administration_hour']<=row['documentation_hour']<=24: raise ValueError('Medication cutoff violation')
        pointer=f'/strict_24h_evidence/medication_events/{i}'
        add({'resourceType':'MedicationAdministration','status':'unknown',
             'medicationCodeableConcept':{'text':row.get('medication') or 'Medication not recorded'},
             'subject':{'reference':patient},'context':{'reference':encounter},
             'effectivePeriod':{'extension':[{'url':EXT+'observed-hour','valueDecimal':row['administration_hour']}]},
             'extension':extensions(pointer,row,'Observed and documented by admission +24h'),
             **({'note':[{'text':row['event_txt']}]} if row.get('event_txt') else {})},f'medication-{i}',pointer)
    # Tabular source rows are structured data, never authored clinical documents.
    for section in ('triage','ed_vitals_charttime_only','home_medications_charttime_only'):
        for i,row in enumerate(supp[section]):
            hour=row.get('chart_hour',row.get('arrival_hour'))
            if hour is None or hour>24: raise ValueError('Supplemental cutoff violation')
            pointer=f'/supplementary_context/{section}/{i}'
            ext=extensions(pointer,row,'ED arrival proxy' if section=='triage' else 'ED chart time; documentation time unavailable')
            if section=='home_medications_charttime_only':
                add({'resourceType':'MedicationStatement','status':'unknown',
                     'medicationCodeableConcept':{'text':row.get('name') or 'Medication not recorded'},
                     'subject':{'reference':patient},'context':{'reference':encounter},
                     'category':{'text':'Medication history'},'extension':ext},f'{section}-{i}',pointer)
                continue
            components=[]
            for field,value in row.items():
                if field in ('arrival_hour','chart_hour','event_clock'): continue
                component={'code':{'coding':[{'system':CODE+'mimic-ed-field','code':field}],'text':field}}
                if value is None:
                    component['dataAbsentReason']={'coding':[{'system':'http://terminology.hl7.org/CodeSystem/data-absent-reason','code':'unknown'}]}
                elif isinstance(value,bool): component['valueBoolean']=value
                elif isinstance(value,(int,float)):
                    if not math.isfinite(value): raise ValueError('Non-finite source value')
                    component['valueQuantity']={'value':value}
                else: component['valueString']=str(value) if str(value) else None
                # FHIR cannot represent an empty string as a populated primitive.
                if component.get('valueString','not-empty') is None:
                    del component['valueString'];component['dataAbsentReason']={'text':'Empty source field'}
                components.append(component)
            add({'resourceType':'Observation','status':'unknown',
                 'category':[{'coding':[{'system':'http://terminology.hl7.org/CodeSystem/observation-category','code':'survey' if section=='triage' else 'vital-signs'}]}],
                 'code':{'coding':[{'system':CODE+'mimic-ed-table','code':section}],
                         'text':'ED triage data' if section=='triage' else 'ED vital signs'},
                 'subject':{'reference':patient},'encounter':{'reference':encounter},
                 'component':components,'extension':ext},f'{section}-{i}',pointer)
    for i,row in enumerate(supp['ed_phase_labs_available_by_cutoff']):
        if not row['observed_hour']<0 or not row['observed_hour']<=row['available_hour']<=24: raise ValueError('ED lab cutoff violation')
        observation(row,f'/supplementary_context/ed_phase_labs_available_by_cutoff/{i}',f'ed-lab-{i}',assurance='ED-phase sample before admission; result documented by admission +24h')
    entries=[{'fullUrl':'https://clinical-agent-sim.invalid/fhir/'+r['resourceType']+'/'+r['id'],
              'resource':r,'request':{'method':'PUT','url':r['resourceType']+'/'+r['id']}} for r in resources]
    return {'resourceType':'Bundle','type':'transaction','entry':entries},ledger,patient,encounter


def prepare(source,output):
    source,output=Path(source).resolve(),Path(output).resolve()
    if output.exists(): raise ValueError('Choose a fresh versioned output')
    manifest=json.loads((source/'manifest.private.json').read_text())
    if not manifest.get('public_demo_only'): raise ValueError('Expected public demo')
    output.mkdir(parents=True,mode=0o700);catalog=[];counts=Counter();all_ids=set()
    for case in manifest['cases']:
        case_id=case['id'];path=source/case_id/'visible.json'
        if sha(path)!=case['visible_sha256']: raise ValueError('Visible source changed')
        visible=json.loads(path.read_text());bundle,ledger,patient,encounter=convert(visible,case_id)
        out=output/case_id;out.mkdir(mode=0o700);(out/'private').mkdir(mode=0o700)
        write_json(out/'bundle.json',bundle)
        types=Counter(e['resource']['resourceType'] for e in bundle['entry']);counts.update(types)
        ids={e['request']['url'] for e in bundle['entry']}
        if len(ids)!=len(bundle['entry']) or ids&all_ids: raise ValueError('Resource identity collision')
        all_ids.update(ids)
        case_manifest={'converter':'mimic-frozen-packet/0.3-original-data','fhir_version':'4.0.1','bundle_sha256':sha(out/'bundle.json'),
            'patient_reference':patient,'encounter_reference':encounter,'resource_counts':dict(types),
            'temporal_policy':'Fixed admission +24h. Times are hours since admission; negative hours precede admission. Strict events require observation and documentation by +24h. ED context is separately labelled with weaker timing assurance.',
            'task_policy':'Read-only chart consultation. No new tests, time progression or clinical scoring. Unreported findings remain unknown.',
            'documentation_policy':'Original documentation only. This source contains structured ED rows, not original clinical notes.',
            'ed_unit_policy':'ED numeric fields retain original values without unit inference or conversion; source temperature units may be inconsistent.',
            'source_limitations':visible['strict_24h_evidence']['limitations'],
            'supplementary_warning':visible['supplementary_context']['warning'],
            'source_visible_sha256':case['visible_sha256'],'clinical_validation':False,'fhir_validation':'pending'}
        write_json(out/'manifest.json',case_manifest)
        write_json(out/'private/projection.json',{'source':str(path),'sha256':case['visible_sha256'],
             'patient_cluster':case['patient_cluster'],'ledger':ledger,
             'identity_policy':'Admission-isolated surrogate Patient; same-person linkage remains private.'})
        catalog.append({'id':case_id,'label':'MIMIC '+case_id,'bundle':case_id+'/bundle.json',
                        'bundle_sha256':case_manifest['bundle_sha256']})
    write_json(output/'cohort.json',{'version':'mimic-fhir-cohort/0.3-original-data','cases':catalog,'clinical_scoring':False})
    report={'cases':len(catalog),'source_patients':manifest['unique_patients'],'resource_counts':dict(counts),
            'source_cohort':str(source),'identity_policy':'43 admission-isolated Patient resources represent 26 source patients; never split repeated patients across evaluation partitions.',
            'mapping':'Base FHIR R4 with declared local extensions and source codes; not US Core or MIMIC implementation-guide conformance.',
            'private_inputs_not_converted':True,'clinical_validation':False}
    write_json(output/'manifest.private.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('output',type=Path)
    a=p.parse_args();print(json.dumps(prepare(a.source,a.output),indent=2))
