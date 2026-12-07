"""Build development release two from pinned sources. Never called by a model tool."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import synthea
from .api_smoke import Client
from .snapshot import load_snapshot
from .view_eval import (BASE, COHORT, ROOT, independent_references, read, reference_fields,
                        sha, write, snapshot_pin, save_release)

DESIGN = ROOT / 'config/evals/v2/design.json'
ORIGINAL = ROOT / 'outputs/synthea-fhir-r4/v0.1/encounter-001/manifest.json'
DOC_CHART = 'document-history'
DOC_BASE = 'http://127.0.0.1:8218/fhir'


def select_admissions(rows, excluded):
    """One admission per source patient. Break ties without consulting answers."""
    blocked = next(r['group'] for r in rows if r['chart'] == excluded)
    groups = defaultdict(list)
    for row in rows:
        if row['group'] != blocked:
            groups[row['group']].append(row)
    def rank(row):
        return (-row['events'], -int(row['triage']), -row['size'], row['chart'])
    return sorted((min(group, key=rank) for group in groups.values()), key=lambda r: r['chart'])


def admissions(design):
    if sha(COHORT / 'cohort.json') != design['cohort_sha256']:
        raise ValueError('Unexpected source cohort')
    pins = {r['id']: r['bundle_sha256'] for r in read(COHORT / 'cohort.json')['cases']}
    rows = []
    for item in read(COHORT / 'private/registration.json'):
        chart = item['chart_id']
        path = COHORT / chart / 'bundle.json'
        if not read(path.with_name('manifest.json'))['converter'].startswith('mimic-frozen-packet/'):
            continue
        original = Path(item['source_bundle'])
        if sha(original) != pins[chart]:
            raise ValueError('Source registration changed')
        group = read(original.parent / 'private/projection.json')['patient_cluster']
        access, _ = load_snapshot(path, BASE, pins[chart])
        targets = independent_references(chart, access.expected)
        rows.append(dict(chart=chart, group=group, size=len(access.expected), pin=pins[chart],
                         triage=bool(targets['presentation']['inventory']),
                         events=len(targets['medication_administration']['inventory'])))
    selected = select_admissions(rows, design['excluded_index_chart'])
    if len(rows) != 43 or len(selected) != 25 or len({r['chart'] for r in rows}) != len(rows):
        raise ValueError('Unexpected admission grouping')
    return selected


def document_snapshot(output, design):
    """Union complete encounter slices from the same export, retaining original attachments."""
    manifest = read(ORIGINAL)
    paths = [Path(i['path']) for i in manifest['inputs']]
    if [sha(p) for p in paths] != design['synthea_sha256']:
        raise ValueError('Unexpected Synthea inputs')
    visits = sorted((datetime.fromisoformat(r['period']['start']), 'Encounter/' + r['id'])
                    for e in read(paths[0])['entry'] if (r := e['resource'])['resourceType'] == 'Encounter')
    entries = {}
    with TemporaryDirectory() as tmp:
        for index in design['encounter_positions']:
            encounter = visits[index][1]
            if encounter == manifest['encounter_reference']:
                raise ValueError('The pilot encounter must remain separate')
            folder = Path(tmp) / str(index)
            synthea.prepare(paths[0], encounter, folder, paths[1:])
            for entry in read(folder / 'bundle.json')['entry']:
                key = entry['request']['url']
                if entries.setdefault(key, entry) != entry:
                    raise ValueError('Conflicting source copies')
    output.mkdir(parents=True, mode=0o700)
    path = output / 'bundle.json'
    write(path, dict(resourceType='Bundle', type='transaction', entry=[entries[k] for k in sorted(entries)]))
    write(output / 'manifest.json', dict(bundle_sha256=sha(path), fhir_version='4.0.1',
          temporal_policy='Selected encounters at export time. Gaps exist and statuses can reflect later updates.',
          task_policy='Retrospective document review only. No admission cutoff or complete longitudinal history.',
          inputs_sha256=design['synthea_sha256'], encounter_positions=design['encounter_positions']))
    return load_snapshot(path, DOC_BASE)


def medication_key(fields, anchors):
    delays, separate = {}, []
    for ref, field in fields.items():
        row = field['source_row']
        if ref in anchors:
            # The source clocks have minute precision. Remove floating point
            # conversion noise before testing the inclusive one-hour boundary.
            minutes = (row['documentation_hour'] - row['administration_hour']) * 60
            if minutes < 0 or abs(minutes - round(minutes)) > 1e-6:
                raise ValueError('Expected ordered, minute-resolution source clocks')
            delays[ref] = round(minutes)
        if (row.get('event_txt') or '').lower().startswith(('hold', 'partial', 'stopped', 'not started')):
            separate.append(ref)
    return dict(delay_minutes=delays, delayed_at_least_one_hour=sorted(k for k, v in delays.items() if v >= 60),
                other_event_types=sorted(separate))


def document_targets(fields):
    """Each selected date must have exactly one distinct readable body and its copy."""
    dates = defaultdict(list)
    bodies = set()
    for ref, field in fields.items():
        stamp = field.get('date') or field['clocks']['effectiveDateTime']
        dates[datetime.fromisoformat(stamp).date()].append(ref)
    for refs in dates.values():
        hashes = {fields[r]['inline_text'][0]['sha256'] for r in refs}
        if (len(refs) != 2 or len(hashes) != 1 or hashes & bodies
                or any(len(fields[r]['inline_text']) != 1 for r in refs)):
            raise ValueError('Expected a different readable note and one duplicate on each date')
        bodies.update(hashes)
    if len(dates) != 3:
        raise ValueError('Expected three visit dates')
    first, last = sorted(dates[min(dates)]), sorted(dates[max(dates)])
    return dict(earliest=first, latest=last, compare=sorted(first + last))


def build(output):
    design = read(DESIGN)
    selected = admissions(design)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    snapshots, questions, references = {}, [], {}
    def add(chart, task, question, target, suffix=''):
        identity = chart + '.' + task + suffix
        questions.append(dict(id=identity, chart=chart, task=task, question=question))
        references[identity] = dict(**target, checks=design[task]['checks'])

    controls = design['empty_administration_controls']
    for row in selected:
        chart = row['chart']
        access, pin = load_snapshot(COHORT / chart / 'bundle.json', BASE, row['pin'])
        snapshots[chart] = snapshot_pin(access, pin)
        targets = independent_references(chart, access.expected)
        for task in ('presentation', 'medication_administration'):
            target = targets[task]
            fields = {ref: reference_fields(access.expected[ref]) for ref in target['inventory']}
            target['source_fields'] = fields
            if task == 'medication_administration':
                if not fields:
                    if not controls:
                        continue
                    controls -= 1
                target.update(medication_key(fields, target['anchors']))
            add(chart, task, design[task]['question'], target)

    access, pin = document_snapshot(output / DOC_CHART, design)
    snapshots[DOC_CHART] = snapshot_pin(access, pin)
    inventory = independent_references(DOC_CHART, access.expected)['documentation']['inventory']
    fields = {ref: reference_fields(access.expected[ref]) for ref in inventory}
    for variant, anchors in document_targets(fields).items():
        target = dict(anchors=anchors, inventory=inventory, source_fields=fields,
                      guidance='Accept equivalent copies for content. Check both records for duplicate and status claims.')
        add(DOC_CHART, 'documentation', design['documentation']['questions'][variant], target, '.' + variant)
    return save_release(output, 'expanded', questions, references, snapshots, design_sha256=sha(DESIGN))


def publish_documents(folder):
    """Explicit setup on the isolated loopback instance. Never overwrite a populated server."""
    from .view_eval import candidates
    manifest, _ = candidates(folder)
    pin = manifest['snapshots'][DOC_CHART]['bundle_sha256']
    access, _ = load_snapshot(folder / DOC_CHART / 'bundle.json', DOC_BASE, pin)
    client = Client(DOC_BASE, folder / 'private/document-import' / str(uuid4()))
    if client.request('GET', 'metadata').get('fhirVersion') != '4.0.1':
        raise ValueError('Expected FHIR R4')
    count = client.request('GET', 'Patient?_summary=count').get('total')
    if count == 1:
        access.chart()  # An existing matching chart needs no writes on a rebuild.
        return
    if count != 0:
        raise ValueError('Use an empty isolated server')
    transaction = deepcopy(access.public_bundle)
    for entry in transaction['entry']:
        entry['request']['ifNoneMatch'] = '*'
    result = client.request('POST', '', transaction)
    if result.get('type') != 'transaction-response' or len(result['entry']) != len(access.expected):
        raise ValueError('Unexpected transaction response')
    access.chart()
