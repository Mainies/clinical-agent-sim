"""Prepare a retrospective Synthea encounter slice for local interface testing.

This is export-time chart state, not reconstruction of what was known at encounter
end. Diagnoses and note contents remain visible. It is not a diagnostic benchmark.
"""
import argparse
from collections import Counter
import copy
import hashlib
import json
import tempfile
from pathlib import Path

from .convert import write_json


CLINICAL_TYPES = {
    'Condition', 'Observation', 'DiagnosticReport', 'DocumentReference',
    'MedicationRequest', 'MedicationAdministration', 'Procedure', 'ImagingStudy',
    'AllergyIntolerance', 'Immunization', 'CarePlan', 'CareTeam',
}
SUPPORT_TYPES = {'Organization', 'Practitioner', 'PractitionerRole', 'Location', 'Medication', 'Device'}


def references(value):
    if isinstance(value, dict):
        if isinstance(value.get('reference'), str):
            yield value['reference']
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def linked(resource, encounter_aliases):
    context = resource.get('context', {})
    refs = [resource.get('encounter', {}).get('reference'), context.get('reference')]
    refs.extend(r.get('reference') for r in context.get('encounter', []))
    return bool(set(refs) & encounter_aliases)


def prepare(source, encounter_ref, output, support=()):
    source, output = Path(source), Path(output)
    if output.exists():
        raise ValueError('Choose a fresh versioned output directory')
    inputs, lookup, originals = [], {}, {}
    primary = []
    for path in [source, *map(Path, support)]:
        raw = path.read_bytes()
        inputs.append({'path':str(path), 'sha256':hashlib.sha256(raw).hexdigest()})
        bundle = json.loads(raw)
        if bundle.get('resourceType') != 'Bundle':
            raise ValueError('Expected FHIR Bundle')
        for entry in bundle.get('entry', []):
            r = entry['resource']
            key = f"{r['resourceType']}/{r['id']}"
            if key in originals and originals[key] != r:
                raise ValueError('Conflicting resource identity')
            originals[key] = r
            for alias in (key, entry.get('fullUrl')):
                if alias:
                    if alias in lookup and lookup[alias] != key:
                        raise ValueError('Conflicting reference alias')
                    lookup[alias] = key
            if path == source:
                primary.append(key)
    # Synthea uses conditional references for providers. Resolve them against the
    # explicitly supplied support bundles, requiring a unique identifier match.
    identifiers = {}
    for key, r in originals.items():
        for ident in r.get('identifier', []):
            if ident.get('system') and ident.get('value'):
                alias = f"{r['resourceType']}?identifier={ident['system']}|{ident['value']}"
                identifiers.setdefault(alias, set()).add(key)
    lookup.update({alias:next(iter(keys)) for alias,keys in identifiers.items() if len(keys)==1})
    encounter_key = lookup[encounter_ref]
    encounter = originals[encounter_key]
    if encounter['resourceType'] != 'Encounter' or encounter_key not in primary:
        raise ValueError('Select an encounter from the patient source')
    patient_key = lookup[encounter['subject']['reference']]
    if not patient_key.startswith('Patient/'):
        raise ValueError('Encounter must reference a Patient')
    aliases = {alias for alias,key in lookup.items() if key == encounter_key}
    selected = {patient_key, encounter_key}
    selected.update(key for key in primary if originals[key]['resourceType'] in CLINICAL_TYPES
                    and linked(originals[key], aliases))
    for key in selected - {patient_key}:
        subject = originals[key].get('subject', {}).get('reference')
        if subject and lookup.get(subject) != patient_key:
            raise ValueError('Encounter-linked resource has a different patient')
    # Include only reference dependencies such as medications and providers.
    # Never pull another encounter or unrelated patient evidence into the slice.
    pending = list(selected)
    while pending:
        key = pending.pop()
        for ref in references(originals[key]):
            if ref.startswith('#'):
                continue
            target = lookup.get(ref)
            if target is None:
                raise ValueError(f'Unresolved source reference in {key}: {ref}')
            if target not in selected:
                if originals[target]['resourceType'] not in SUPPORT_TYPES:
                    raise ValueError(f'Reference would cross encounter scope: {key} -> {target}')
                selected.add(target)
                pending.append(target)
    ledger, entries = [], []
    def rewrite(value):
        if isinstance(value, dict):
            return {k:(lookup[v] if k == 'reference' and isinstance(v,str) and not v.startswith('#') else rewrite(v))
                    for k,v in value.items()}
        if isinstance(value, list):
            return [rewrite(v) for v in value]
        return value
    for key in sorted(selected):
        original = originals[key]
        r = rewrite(copy.deepcopy(original))
        # Export profiles/version metadata are not a conformance claim for this
        # derived base-R4 slice. Preserve them in the private source ledger.
        meta = r.pop('meta', None)
        ledger.append({'resource':key, 'original_resource':original,
                       'changes':['Bundle reference aliases normalized to ResourceType/id',
                                  'Transaction POST changed to PUT to preserve IDs'] +
                                 (['Export meta removed; retained here'] if meta else [])})
        entries.append({'fullUrl':f'https://clinical-agent-sim.invalid/fhir/{key}',
                        'resource':r, 'request':{'method':'PUT','url':key}})
    bundle = {'resourceType':'Bundle','type':'transaction','entry':entries}
    output.mkdir(parents=True, mode=0o700)
    (output/'private').mkdir(mode=0o700)
    write_json(output/'bundle.json',bundle)
    manifest = {'converter':'synthea-encounter-slice/0.1','fhir_version':'4.0.1',
        'inputs':inputs, 'patient_reference':patient_key, 'encounter_reference':encounter_key,
        'encounter_period':encounter.get('period', {}),
        'bundle_sha256':hashlib.sha256((output/'bundle.json').read_bytes()).hexdigest(),
        'resource_counts':dict(Counter(e['resource']['resourceType'] for e in entries)),
        'temporal_policy':'Retrospective encounter slice of export-time state; no as-of cutoff or reconstructed statuses',
        'task_policy':'Interface and retrospective summary testing only; documented diagnoses visible',
        'scope':'Selected encounter-linked clinical resources, patient and referenced support resources; no longitudinal history added',
        'clinical_review':'not performed','fhir_validation':'pending'}
    write_json(output/'manifest.json',manifest)
    write_json(output/'private'/'source-ledger.json',ledger)
    for item in inputs:
        if hashlib.sha256(Path(item['path']).read_bytes()).hexdigest()!=item['sha256']:
            raise ValueError('Source changed during preparation')
    return manifest


def verify_source(case_dir):
    """Verify a prepared slice against the exact original exports, not its ledger."""
    case_dir = Path(case_dir)
    manifest = json.loads((case_dir/'manifest.json').read_text())
    inputs = manifest['inputs']
    for item in inputs:
        if hashlib.sha256(Path(item['path']).read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Original Synthea input changed')
    raw = (case_dir/'bundle.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest['bundle_sha256']:
        raise ValueError('Synthea bundle hash differs')
    with tempfile.TemporaryDirectory() as tmp:
        rebuilt = Path(tmp)/'source-check'
        prepare(inputs[0]['path'], manifest['encounter_reference'], rebuilt,
                [item['path'] for item in inputs[1:]])
        if json.loads(raw) != json.loads((rebuilt/'bundle.json').read_text()):
            raise ValueError('Synthea slice differs from original resources')
    return {'status':'passed','original_inputs':len(inputs),
            'resources':sum(manifest['resource_counts'].values()),
            'clinical_content_unchanged':True,'source_attachments_unchanged':True,
            'allowed_changes':['Reference aliases normalized','Export meta removed','Transaction envelope changed to PUT']}


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('encounter_reference')
    p.add_argument('output',type=Path)
    p.add_argument('--support',type=Path,action='append',default=[])
    a=p.parse_args()
    result=prepare(a.source,a.encounter_reference,a.output,a.support)
    print(json.dumps({'output':str(a.output),'resource_counts':result['resource_counts']}))
