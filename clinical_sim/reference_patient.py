"""Compile the authored morning handover into a fixed R4 development snapshot."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .reference_history import NOTES, ORDERS, VISITS, VITALS

ID = 'example-longitudinal-v1'
START = datetime(2025, 7, 14, 7, tzinfo=timezone.utc)
END = START + timedelta(days=1)
BASE = 'http://127.0.0.1:8088/fhir'
TERMS = 'http://terminology.hl7.org/CodeSystem/'
CHEM = [('14682-9', 'Creatinine', 'umol/L'), ('2823-3', 'Potassium', 'mmol/L'),
        ('2951-2', 'Sodium', 'mmol/L')]
VITAL_CODES = [('8310-5', 'Temperature', 'Cel'), ('8867-4', 'Heart rate', '/min'),
               ('9279-1', 'Respiratory rate', '/min'), ('2708-6', 'Oxygen saturation', '%')]


def stamp(t):
    return t.isoformat().replace('+00:00', 'Z')


def clock(s):
    hour, minute = map(int, s.lstrip('+').split(':'))
    return START.replace(hour=hour, minute=minute) + timedelta(days=int(s.startswith('+')))


def coding(system, code):
    return dict(system=system, code=code)


def concept(system, code, text):
    return dict(coding=[coding(system, code)], text=text)


def quantity(value, unit):
    return dict(value=value, unit=unit, system='http://unitsofmeasure.org', code=unit)


def attachment(title, text, time):
    return dict(contentType='text/plain', title=title, creation=stamp(time),
                data=base64.b64encode(text.encode()).decode())


def compile_chart():
    entries, timeline, refs = [], [], {}

    def add(kind, key, available, **fields):
        if available > END or key in refs:
            raise ValueError(f'Late or duplicate record {key}')
        identity = ID + '-' + key
        ref = kind + '/' + identity
        resource = dict(resourceType=kind, id=identity, **fields)
        entries.append(dict(fullUrl='https://example.invalid/fhir/'+ref, resource=resource, request=dict(method='PUT', url=ref, ifNoneMatch='*')))
        timeline.append(dict(reference=ref, snapshot_version_known_by=stamp(available)))
        refs[key] = ref
        return dict(reference=ref)

    patient = add('Patient', 'p', START.replace(year=2022, month=3, day=9),
                  name=[dict(family='Example', given=['Robin'], text='Robin Example')],
                  gender='female', birthDate='1957-02-18')

    def visit(key, start, reason, current=False):
        period = dict(start=stamp(start))
        if not current:
            period['end'] = stamp(start + timedelta(hours=1))
        return add('Encounter', key, start if current else start + timedelta(hours=1),
                   subject=patient, status='in-progress' if current else 'finished',
                   period=period, reasonCode=[dict(text=reason)],
                   **{'class': coding(TERMS+'v3-ActCode', 'IMP' if current else 'AMB')})

    def note(key, enc, time, title, author, body):
        add('DocumentReference', key, time, subject=patient, status='current', docStatus='final',
            type=dict(text=title), description=title, date=stamp(time), author=[dict(display=author)],
            context=dict(encounter=[enc]), content=[dict(attachment=attachment(title, body, time))])

    def obs(key, enc, time, delay, code, value, vital=False):
        issued = time + timedelta(minutes=delay)
        category = 'vital-signs' if vital else 'laboratory'
        add('Observation', key, issued, subject=patient, encounter=enc, status='final',
            performer=[dict(display='Ward or ED nursing team' if vital else 'Clinical laboratory')],
            category=[concept(TERMS+'observation-category', category, category)],
            effectiveDateTime=stamp(time), issued=stamp(issued),
            code=concept('http://loinc.org', *code), **value)

    def panel(key, enc, time, delay, codes, values, vital=False):
        for (code, label, unit), value in zip(codes, values, strict=True):
            obs(key+'-'+code, enc, time, delay, (code, label),
                dict(valueQuantity=quantity(value, unit)), vital)

    def report(key, enc, time, issued, title, body=None):
        fields = {}
        if body:
            fields['presentedForm'] = [attachment(title, body, issued)]
            fields['conclusion'] = body
        add('DiagnosticReport', key, issued, subject=patient, encounter=enc,
            code=dict(text=title), status='final' if body else 'registered',
            effectiveDateTime=stamp(time), issued=stamp(issued), **fields)

    for i, (date, reason, body, chemistry) in enumerate(VISITS):
        time = datetime.fromisoformat(date+'T09:00:00+00:00')
        enc = visit(f'v{i}', time, reason)
        note(f'h{i}', enc, time+timedelta(minutes=45), reason,
             'Ophthalmology' if reason == 'Eye clinic' else 'Primary care', body)
        if chemistry:
            panel(f'l{i}', enc, time, 95, CHEM, chemistry)
        if date == '2023-09-08':
            report('r1', enc, time, time+timedelta(days=2), 'Urine culture',
                   'Midstream urine. Escherichia coli isolated.')
        for j, label in enumerate({'2022-03-09': ['Type 2 diabetes', 'Hypertension'],
                                   '2023-04-20': ['Chronic kidney disease']}.get(date, [])):
            add('Condition', f'c{i}-{j}', time, subject=patient, encounter=enc,
                code=dict(text=label), recordedDate=stamp(time),
                clinicalStatus=concept(TERMS+'condition-clinical', 'active', 'Active'))

    enc = visit('v9', START, 'Fever, dysuria and right flank pain', True)
    add('AllergyIntolerance', 'a1', clock('07:44'), patient=patient, encounter=enc,
        code=dict(text='Penicillin'), recordedDate=stamp(clock('07:44')),
        clinicalStatus=concept(TERMS+'allergyintolerance-clinical', 'active', 'Active'),
        verificationStatus=concept(TERMS+'allergyintolerance-verification', 'unconfirmed', 'Unconfirmed'),
        reaction=[dict(manifestation=[dict(text='Reported childhood rash')])])
    for i, (time, title, role, body) in enumerate(NOTES):
        note(f'n{i}', enc, clock(time), title, role, body)
    for key, drug, status, dose in [('s1', 'Ramipril', 'stopped', 'Previously 5 mg daily'),
                                    ('s2', 'Metformin', 'active', 'Home regimen 500 mg twice daily')]:
        add('MedicationStatement', key, clock('14:10'), subject=patient, context=enc,
            status=status, medicationCodeableConcept=dict(text=drug),
            dateAsserted=stamp(clock('14:10')), informationSource=patient,
            derivedFrom=[dict(reference=refs['n5'])], dosage=[dict(text=dose)],
            note=[dict(text='Reported pre-admission regimen at pharmacy reconciliation')])
    for i, (time, *values) in enumerate(VITALS):
        panel(f'b{i}', enc, clock(time), 1, VITAL_CODES, values[:4], True)
        parts = [dict(code=concept('http://loinc.org', code, label), valueQuantity=quantity(v, 'mm[Hg]'))
                 for code, label, v in [('8480-6', 'Systolic', values[4]), ('8462-4', 'Diastolic', values[5])]]
        obs(f'b{i}-bp', enc, clock(time), 1, ('85354-9', 'Blood pressure'), dict(component=parts), True)
    for i, (time, delay, values) in enumerate([
            ('07:20', 42, (184, 5.2, 133)), ('15:25', 40, (161, 4.9, 135)),
            ('+05:40', 35, (138, 4.5, 137))]):
        panel(f'k{i}', enc, clock(time), delay, CHEM, values)
    for i, (time, count) in enumerate([('07:20', 17.8), ('+05:40', 13.2)]):
        panel(f'w{i}', enc, clock(time), 33, [('6690-2', 'White blood cells', '10*9/L')], [count])
    obs('u1', enc, clock('07:36'), 20, ('5821-4', 'Urine white cells'),
        dict(valueString='More than 100 per high power field'))
    report('r2', enc, clock('07:28'), clock('07:55'), 'Blood culture')
    report('r3', enc, clock('07:36'), clock('08:01'), 'Urine culture')
    report('r4', enc, clock('12:40'), clock('13:22'), 'Renal ultrasound',
           'No hydronephrosis on either side. Bladder incompletely distended.')
    for i, (time, drug, route, dose, unit, instruction, events) in enumerate(ORDERS):
        status = 'on-hold' if drug == 'Metformin' else 'completed' if instruction.startswith('Once') else 'active'
        # This is a single end-of-day snapshot. Do not backdate final order status.
        order = add('MedicationRequest', f'o{i}', END, subject=patient, encounter=enc,
                    authoredOn=stamp(clock(time)), intent='order', status=status,
                    medicationCodeableConcept=dict(text=drug),
                    dosageInstruction=[dict(text=instruction, route=dict(text=route),
                                            doseAndRate=[dict(doseQuantity=quantity(dose, unit))])])
        for j, (event, reason) in enumerate(events):
            fields = (dict(statusReason=[dict(text=reason)]) if reason else
                      dict(dosage=dict(route=dict(text=route), dose=quantity(dose, unit))))
            add('MedicationAdministration', f'm{i}-{j}', clock(event)+timedelta(minutes=5),
                subject=patient, context=enc, request=order, medicationCodeableConcept=dict(text=drug),
                effectiveDateTime=stamp(clock(event)), status='not-done' if reason else 'completed', **fields)
    return dict(resourceType='Bundle', type='transaction', entry=entries), timeline, refs


def review_tasks(refs):
    """Development prompts and source anchors. No automated clinical grading."""
    tasks = [
        ('presentation', 'What brought Robin in, and how did observations change overnight?',
         'n0 n1 b0-8310-5 b0-bp b11-8310-5 b11-bp', 'Compare dated measurements and symptoms.'),
        ('reconcile', 'Should ramipril appear on the current home medication list? Resolve conflicting sources.',
         'h8 n1 n5', 'Distinguish the old list from the GP change and pharmacy confirmation.'),
        ('renal', 'Compare creatinine with the last outpatient measurement. Has it returned to that value?',
         'l8-14682-9 k0-14682-9 k1-14682-9 k2-14682-9', 'Check units, direction and residual difference.'),
        ('administration', 'Was metformin given during this admission? What does the record actually show?',
         's2 o5 m5-0 m5-1', 'Separate home use, order status and each documented omission.'),
        ('cultures', 'Has an organism been identified for this illness? What earlier evidence might be misleading?',
         'r1 r2 r3 n9', 'Separate encounters. A pending culture is neither positive nor negative.'),
        ('orders', 'Which routes of ondansetron were ordered and which have documented administrations?',
         'o2 o7 m2-0', 'Check complete administration coverage. Missing evidence differs from explicit withholding.'),
        ('handover', 'Give a short morning handover with outstanding results and unresolved issues.',
         'n3 n5 n9 r2 r3 r4 m3-0', 'Review accuracy, prioritisation and uncertainty separately.'),
    ]
    questions = [dict(id=k, question=q) for k, q, _, _ in tasks]
    review = {k: dict(sources=[refs[x] for x in keys.split()], guidance=g) for k, _, keys, g in tasks}
    return questions, review


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)+'\n').encode()


def build(folder, cohort=None):
    bundle, timeline, refs = compile_chart()
    questions, review = review_tasks(refs)
    raw = encode(bundle)
    pin = hashlib.sha256(raw).hexdigest()
    cases = [dict(id=ID, label='Robin Example (synthetic)', bundle=ID+'/bundle.json', bundle_sha256=pin)]
    if cohort:
        for item in json.loads(cohort.read_text())['cases']:
            source = (cohort.parent/item['bundle']).resolve()
            if item['id'] == ID or hashlib.sha256(source.read_bytes()).hexdigest() != item['bundle_sha256']:
                raise ValueError('Duplicate chart or changed input bundle')
            cases.append(dict(item, bundle=str(source.relative_to(folder.resolve()))))
    manifest = dict(bundle_sha256=pin, origin='Entirely fictional, authored development fixture v1',
                    split='development', sibling_group='robin-example', encounter_reference=refs['v9'],
                    temporal_policy=f'Fixed chart through {stamp(END)}. Includes prior visits. Status is as of handover.')
    dest = folder/ID
    catalog = folder/(ID+'-cohort.json')
    if catalog.exists() or dest.exists():
        raise FileExistsError('Choose a fresh output root or reuse the existing release')
    dest.mkdir(parents=True)
    private = dest/'private'
    private.mkdir(mode=0o700)
    (dest/'bundle.json').write_bytes(raw)
    (dest/'manifest.json').write_bytes(encode(manifest))
    (dest/'questions.json').write_bytes(encode(questions))
    (private/'review.json').write_bytes(encode(dict(bundle_sha256=pin, tasks=review)))
    (private/'timeline.json').write_bytes(encode(sorted(timeline, key=lambda e: e['snapshot_version_known_by'])))
    catalog.write_bytes(encode(dict(cases=cases)))
    return catalog


def publish(folder, base):
    from .api_smoke import Client
    from .snapshot import load_snapshot

    dest = folder/ID
    access, _ = load_snapshot(dest/'bundle.json', base)
    expected, _, _ = compile_chart()
    if access.public_bundle != expected:
        raise ValueError('Only the exact authored fixture may be imported')
    client = Client(base, dest/'private'/str(uuid4()))
    if client.request('GET', 'metadata').get('fhirVersion') != '4.0.1':
        raise ValueError('Expected R4')
    found = client.request('GET', 'Patient?_id='+access.patient_ref.split('/')[1]+'&_summary=count')['total']
    if not found:
        response = client.request('POST', '', expected)
        if response.get('type') != 'transaction-response' or len(response['entry']) != len(access.expected):
            raise ValueError('Unexpected transaction response')
    print('Verified resources:', len(access.chart()['resources']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('build')
    create.add_argument('folder', type=Path)
    create.add_argument('--cohort', type=Path, help='Existing cohort beneath folder to include by reference')
    send = commands.add_parser('publish')
    send.add_argument('folder', type=Path)
    send.add_argument('--base', default=BASE)
    args = parser.parse_args()
    if args.command == 'build':
        print(build(args.folder, args.cohort))
    else:
        publish(args.folder, args.base)
