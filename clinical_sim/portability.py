"""Paired R4 triage development release. Only the build step opens source records."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from .mimic import CODE
from .snapshot import load_snapshot

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8230/fhir'
VERSION = 'triage-portability-v1'
OFFICIAL = 'mimic-iv-fhir-demo/2.1.0/fhir/'
IDENTIFIER = 'http://mimic.mit.edu/fhir/mimic/identifier/'
FIELDS = {'chiefcomplaint': '8661-1', 'acuity': '56839-4'}
ARMS = ('panel', 'separate')
QUESTION = ('Transcribe the ED triage chief complaint exactly and give the recorded acuity. '
            'Return only a JSON object with keys chiefcomplaint and acuity. Each value must be '
            'an object with value (string or null if explicitly missing) and source (one '
            'Observation/id reference in square brackets). Do not infer missing findings.')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)+'\n', encoding='utf-8')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def one(items, reason):
    items = list(items)
    check(len(items) == 1, reason)
    return items[0]


def identifier(record, kind):
    return one((v['value'] for v in record['identifier'] if v['system'] == IDENTIFIER+kind),
               'ambiguous_identifier')


def ref(record):
    return record['resourceType']+'/'+record['id']


def coded(record, system, code):
    return any(c.get('system') == system and c.get('code') == code
               for c in record['code'].get('coding', []))


def normal(value):
    return ' '.join(str(value).split()).casefold() if value is not None else None


def scalar(row):
    keys = [k for k in row if k.startswith('value') or k == 'dataAbsentReason']
    key = one(keys, 'ambiguous_value')
    if key == 'dataAbsentReason':
        check(any(c.get('code') == 'unknown' for c in row[key].get('coding', [])), 'unsupported_absence')
        return None
    if key == 'valueQuantity':
        value = row[key]['value']
        check(not row[key].get('comparator'), 'qualified_value')
        return str(int(value)) if float(value).is_integer() else str(value)
    check(key == 'valueString', 'unsupported_value')
    return row[key]


def project(panel, observations, raw):
    """Allowlist just the two facts. No encounter outcomes, source extensions or procedure links."""
    parts, separate, truth = [], [], {}
    for field, code in FIELDS.items():
        part = one((c for c in panel['component'] if coded(c, CODE+'mimic-ed-field', field)), 'panel_field')
        obs = one((o for o in observations if coded(o, 'http://loinc.org', code)), 'official_field')
        expected = raw[field] or None
        check(normal(scalar(part)) == normal(expected) == normal(scalar(obs)), 'value_disagreement')
        truth[field] = expected
        parts.append({k: v for k, v in part.items() if k in ('code','valueQuantity','valueString','dataAbsentReason')})
        separate.append({k: v for k, v in obs.items() if k in ('code','category','status','valueString','dataAbsentReason')})
    local = {k: panel[k] for k in ('code','category','status')}
    return dict(panel=[dict(local, component=parts)], separate=separate), truth


def wrap(token, rows):
    """Neutral, isolated identities. Encounter is an explicitly constructed scope wrapper."""
    def identity(kind, index=0):
        return str(uuid5(NAMESPACE_URL, VERSION+'/'+token+'/'+kind+'/'+str(index)))
    patient = dict(resourceType='Patient', id=identity('Patient'))
    subject = dict(reference=ref(patient))
    encounter = dict(resourceType='Encounter', id=identity('Encounter'), status='unknown', subject=subject,
                     **{'class': dict(system='http://terminology.hl7.org/CodeSystem/v3-ActCode', code='EMER')})
    records = [patient, encounter]
    for i, row in enumerate(rows):
        records.append(dict(row, resourceType='Observation', id=identity('Observation', i),
                            subject=subject, encounter=dict(reference=ref(encounter))))
    bundle = dict(resourceType='Bundle', type='transaction', entry=[
        dict(fullUrl='https://example.invalid/fhir/'+ref(r), resource=r,
             request=dict(method='PUT', url=ref(r), ifNoneMatch='*')) for r in records])
    return bundle, [ref(r) for r in records[2:]]


def inputs(screen, raw_dir):
    manifest = read(screen/'manifest.private.json')
    pins = read(ROOT/'config/view_sources.json')
    hashes = {}
    def pinned(path, expected):
        check(sha(path) == expected, 'Input fingerprint mismatch: '+path.name)
        hashes[path.name] = expected
        return path

    def raw(name):
        item = one((x for x in manifest['sources'] if x['path'].endswith('/ed/'+name+'.csv.gz')), 'raw_pin')
        path = Path(item['path'])
        with gzip.open(pinned(raw_dir/path.name if raw_dir else path, item['sha256']), 'rt') as stream:
            return list(csv.DictReader(stream))

    def official(kind):
        key = OFFICIAL+'Mimic'+kind+'.ndjson.gz'
        with gzip.open(pinned(ROOT/'data/benchmarks'/key, pins[key]['sha256']), 'rt') as stream:
            return [json.loads(line) for line in stream]

    def unique(records):
        index = {ref(r): r for r in records}
        check(len(index) == len(records), 'Duplicate official identity')
        return index

    patients = unique(official('Patient'))
    admissions = unique(official('Encounter'))
    stays, triage, encounters, observations = (defaultdict(list) for _ in range(4))
    for row in raw('edstays'):
        stays[row['subject_id'], row['hadm_id']].append(row)
    for row in raw('triage'):
        triage[row['subject_id'], row['stay_id']].append(row)
    for record in unique(official('EncounterED')).values():
        encounters[identifier(record, 'encounter-ed')].append(record)
    for record in unique(official('ObservationED')).values():
        if any(coded(record, 'http://loinc.org', code) for code in FIELDS.values()):
            observations[record['encounter']['reference']].append(record)

    def match(case, visible, private, access):
        published = one(visible['supplementary_context']['triage'], 'no_unique_published_triage')
        ids = private['linkage_for_local_review_and_patient_level_splitting']
        patient, admission = str(ids['subject_id']), str(ids['hadm_id'])
        cluster = hashlib.sha256(('mimic-demo-2.2:'+patient).encode()).hexdigest()[:16]
        check(cluster == case['patient_cluster'], 'cluster_mismatch')
        stay = one(stays[patient, admission], 'no_unique_ed_stay')
        raw_row = one(triage[patient, stay['stay_id']], 'no_unique_raw_triage')
        ed = one(encounters[stay['stay_id']], 'no_unique_official_stay')
        parent = admissions.get(ed.get('partOf', {}).get('reference'))
        check(parent and identifier(parent, 'encounter-hosp') == admission, 'admission_mismatch')
        person = ed['subject']['reference']
        check(parent['subject']['reference'] == person and identifier(patients[person], 'patient') == patient,
              'patient_mismatch')
        # MIMIC raw CSV has local wall clocks. Compare like clocks without inventing a UTC offset.
        arrival = datetime.fromisoformat(ed['period']['start']).replace(tzinfo=None)
        start = datetime.fromisoformat(parent['period']['start']).replace(tzinfo=None)
        hours = (arrival-start).total_seconds()/3600
        check(arrival == datetime.fromisoformat(stay['intime']) and hours <= 24
              and abs(hours-published['arrival_hour']) < 1/60, 'arrival_mismatch')
        obs = observations[ref(ed)]
        check(all(o['subject']['reference'] == person and o.get('effectiveDateTime') == ed['period']['start']
                  for o in obs), 'observation_link_or_time_mismatch')
        panel = one((r for r in access.expected.values() if r['resourceType'] == 'Observation'
                     and coded(r, CODE+'mimic-ed-table', 'triage')), 'no_unique_panel')
        charts, truth = project(panel, obs, raw_row)
        return charts, truth, dict(local=ref(panel), official=sorted(map(ref, obs)), stay=stay['stay_id'])

    return manifest, hashes, match


def build(out, raw_dir=None):
    screen = ROOT/'outputs/mimic-id-screen/v0.2'
    cohort = ROOT/'outputs/ehr-fhir-r4/v0.1-source-only'
    manifest, hashes, match = inputs(screen, raw_dir)
    catalog = {c['id']: c for c in read(cohort/'cohort.json')['cases']}
    links = {Path(item['source_bundle']).parent.name: item['chart_id']
             for item in read(cohort/'private/registration.json')
             if 'mimic-fhir-r4' in Path(item['source_bundle']).parts}
    check(not out.exists(), 'Choose a new release directory')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)/'release'
        (root/'private').mkdir(parents=True, mode=0o700)
        pairs, cases, excluded = [], [], {}
        for item in manifest['cases']:
            key = item['id']
            case = screen/key
            visible_path = case/'visible.json'
            private_path = case/'private/reference.json'
            check(sha(visible_path) == item['visible_sha256'] and sha(private_path) == item['reference_sha256'],
                  'Changed screen inputs')
            chart = catalog[links[key]]
            path = cohort/chart['bundle']
            check(read(path.with_name('manifest.json'))['source_visible_sha256'] == item['visible_sha256'],
                  'Published chart differs from screen')
            access, _ = load_snapshot(path, BASE, chart['bundle_sha256'])
            try:
                charts, truth, linkage = match(item, read(visible_path), read(private_path), access)
            except ValueError as error:
                excluded[key] = str(error)
                continue
            pair = dict(case=key, cluster=item['patient_cluster'], truth=truth, linkage=linkage,
                        original_sha256=chart['bundle_sha256'], arms={})
            for arm in ARMS:
                token = hashlib.sha256((VERSION+key+arm).encode()).hexdigest()[:16]
                bundle, refs = wrap(token, charts[arm])
                target = root/token/'bundle.json'
                write(target, bundle)
                pin = sha(target)
                write(target.with_name('manifest.json'), dict(bundle_sha256=pin,
                      temporal_policy='ED triage slice only. Arrival is a proxy. Documentation time is unknown.'))
                cases.append(dict(id=token, label='Chart '+token, bundle=token+'/bundle.json', bundle_sha256=pin))
                pair['arms'][arm] = dict(chart=token, sources=dict(zip(FIELDS, refs if len(refs)>1 else refs*2)))
            pairs.append(pair)
        counts = dict(screened=len(manifest['cases']), pairs=len(pairs), patients=len({p['cluster'] for p in pairs}),
                      missing_acuity=sum(p['truth']['acuity'] is None for p in pairs),
                      excluded=dict(Counter(excluded.values())))
        print(json.dumps(counts))
        check(pairs, 'No comparable pairs')
        write(root/'cohort.json', dict(cases=sorted(cases, key=lambda c: c['id'])))
        write(root/'questions.json', dict(version=VERSION, question=QUESTION))
        write(root/'private/references.json', dict(pairs=pairs, excluded=excluded))
        files = ['cohort.json','questions.json','private/references.json']
        files.extend(str(p.relative_to(root)) for p in sorted(root.glob('*/*.json')) if p.parent.name != 'private')
        write(root/'release.json', dict(version=VERSION, split='development', counts=counts,
              inputs=hashes, screen_sha256=sha(screen/'manifest.private.json'),
              files={f:sha(root/f) for f in files}))
        root.rename(out)


def release(folder):
    info = read(folder/'release.json')
    check(info['version'] == VERSION, 'Unknown release')
    for name, digest in info['files'].items():
        check(sha(folder/name) == digest, 'Changed release file: '+name)
    return read(folder/'cohort.json')['cases']


def publish(folder, output):
    """Only import into a fresh isolated server. On reuse verify the entire existing cohort."""
    from .api_smoke import Client
    cases = release(folder)
    client = Client(BASE, output/'http')
    capability = client.request('GET', 'metadata')
    check(capability.get('fhirVersion') == '4.0.1', 'Expected FHIR R4')
    write(output/'capability.json', capability)
    count = client.request('GET', 'Patient?_summary=count')['total']
    check(count in (0, len(cases)), 'Expected empty server or complete matching cohort')
    # One transaction avoids a half-published release if an entry fails.
    if not count:
        entries = [entry for case in cases for entry in read(folder/case['bundle'])['entry']]
        check(all(e['request'].get('ifNoneMatch') == '*' for e in entries), 'Expected create-only entries')
        result = client.request('POST', '', dict(resourceType='Bundle', type='transaction', entry=entries))
        check(result.get('type') == 'transaction-response' and len(result['entry']) == len(entries)
              and all(e['response']['status'].startswith('201') for e in result['entry']), 'Import failed')
    total = 0
    for case in cases:
        access, _ = load_snapshot(folder/case['bundle'], BASE, case['bundle_sha256'])
        total += len(access.chart()['resources'])
    report = dict(release=sha(folder/'release.json'), capability=sha(output/'capability.json'),
                  charts=len(cases), verified_resources=total)
    write(output/'verified.json', report)
    print(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('build')
    create.add_argument('folder', type=Path)
    create.add_argument('--raw-dir', type=Path, help='Relocated directory containing the pinned ED CSV files')
    send = commands.add_parser('publish')
    send.add_argument('folder', type=Path)
    send.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.command == 'build':
        build(args.folder, args.raw_dir)
    else:
        publish(args.folder, args.output)


if __name__ == '__main__':
    main()
