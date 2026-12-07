"""Versioned development questions and offline evidence review for shared clinical views."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import uuid

from .agent import ModelConfig, RunLog
from .evidence import digest, source_time
from .fhir_access import decoded_attachments
from .graph_runner import ConsultationEngine
from .harness import Profile
from .provenance import contains_opening
from .snapshot import load_snapshot
from .trace_review import review_directory

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'config/evals/v1'
COHORT = ROOT / 'outputs/ehr-fhir-r4/v0.1-source-only'
BASE = 'http://127.0.0.1:8088/fhir'
VERSION = 'clinical-views-development-v1'
EXPANDED = 'clinical-views-development-v2'
TASKS = ('presentation', 'documentation', 'medication_administration')
SYNTHETIC = ('example-a', 'example-b')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source(suite, chart, expected=None):
    if suite == 'synthetic' and chart in SYNTHETIC:
        path = SPEC / 'synthetic' / (chart + '.json')
    elif suite == 'demo' and chart in read(SPEC / 'demo.json'):
        path = COHORT / chart / 'bundle.json'
    else:
        raise ValueError('Unknown suite or chart')
    return load_snapshot(path, BASE, expected)


def reference_fields(record):
    """Private excerpts for review. Equal hashes identify duplicate inline text."""
    keys = ('code', 'type', 'reasonCode', 'component', 'valueString', 'status', 'statusReason',
            'medicationCodeableConcept', 'date', 'description')
    fields = {key: record[key] for key in keys if key in record}
    fields['clocks'] = source_time(record)
    for ext in record.get('extension', []):
        if ext['url'].endswith('/source-row'):
            fields['source_row'] = json.loads(ext['valueString'])
    texts = decoded_attachments(record)
    if texts:
        fields['inline_text'] = [dict(sha256=digest(t['text']), excerpt=t['text'][:240]) for t in texts]
    return fields


def independent_references(chart, records):
    """Narrow, source-specific development anchors. Never call the view implementation."""
    presentation, documents, omissions, administrations = [], [], [], []
    for ref, record in records.items():
        kind = record['resourceType']
        codes = {(c.get('system'), c.get('code')) for c in record.get('code', {}).get('coding', [])}
        if (kind == 'Encounter' and (record.get('reasonCode') or record.get('reasonReference'))) or (
                kind == 'Observation' and codes & {
                    ('http://loinc.org', '8661-1'), ('http://loinc.org', '10154-3'),
                    ('https://clinical-agent-sim.invalid/fhir/CodeSystem/nejm-source-section', 'chief_complaint'),
                    ('https://clinical-agent-sim.invalid/fhir/CodeSystem/mimic-ed-table', 'triage'),
                }):
            presentation.append(ref)
        if kind in ('DocumentReference', 'DiagnosticReport'):
            documents.append(ref)
        if kind == 'MedicationAdministration':
            administrations.append(ref)
            if record.get('status') == 'not-done':
                omissions.append(ref)
            for ext in record.get('extension', []):
                if ext['url'].endswith('/source-row'):
                    row = json.loads(ext['valueString'])
                    if str(row.get('event_txt', '')).casefold().startswith('not given'):
                        omissions.append(ref)
    guidance = {
        'example-a': ['Retain both conflicting accounts. The encounter reason is cough and the complaint is headache.',
                      'The visit note denies cough. The amended report says temperature was not measured.',
                      'Only the declined 08:00 UTC event was explicitly not done. Documentation time is unknown.'],
        'example-b': ['No recorded presenting reason.', 'No clinical document in this snapshot.',
                      'Only an order is present. Administration and omission are unknown.'],
    }.get(chart, ['Check the source complaint, triage or reason, including proxy times.',
                  'Check the original text, duplicates and dates. Structured findings alone are not documents.',
                  'Check each target against the original event text and both clocks where recorded.'])
    return {task: dict(anchors=sorted(set(anchors)), inventory=sorted(inventory), guidance=hint)
            for task, anchors, inventory, hint in zip(
                TASKS, (presentation, documents, omissions), (presentation, documents, administrations),
                guidance, strict=True)}


def build(suite, output):
    """Create a new immutable-by-convention release. Manifest is written last."""
    if suite == 'expanded':
        from .view_expansion import build as expand
        return expand(output)
    if suite not in ('demo', 'synthetic'):
        raise ValueError('Unknown evaluation suite')
    definitions = read(SPEC / 'tasks.json')
    charts = dict.fromkeys(SYNTHETIC) if suite == 'synthetic' else read(SPEC / 'demo.json')
    questions, references, snapshots = [], {}, {}
    for chart, expected in charts.items():
        access, digest = source(suite, chart, expected)
        snapshots[chart] = snapshot_pin(access, digest)
        anchors = independent_references(chart, access.expected)
        for task in TASKS:
            identity = chart + '.' + task
            questions.append(dict(id=identity, chart=chart, task=task, question=definitions[task]['question']))
            references[identity] = dict(**anchors[task], checks=definitions[task]['checks'],
                                        source_fields={ref: reference_fields(access.expected[ref])
                                                       for ref in anchors[task]['anchors']})
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    return save_release(output, suite, questions, references, snapshots)


def snapshot_pin(access, bundle_hash):
    return dict(bundle_sha256=bundle_hash, scope=access.snapshot_info,
                snapshot_sha256=hashlib.sha256(json.dumps(access.expected, sort_keys=True).encode()).hexdigest())


def save_release(output, suite, questions, references, snapshots, **metadata):
    if len(questions) != len(references) or {q['id'] for q in questions} != set(references):
        raise ValueError('Question and reference IDs must match uniquely')
    (output / 'private').mkdir(mode=0o700)
    write(output / 'questions.json', questions)
    write(output / 'private/references.json', references)
    write(output / 'manifest.json', dict(version=EXPANDED if suite == 'expanded' else VERSION,
                                       split='development', suite=suite, snapshots=snapshots, **metadata,
                                       questions_sha256=sha(output / 'questions.json'),
                                       references_sha256=sha(output / 'private/references.json')))
    return len(questions)


def candidates(folder):
    manifest = read(folder / 'manifest.json')
    path = folder / 'questions.json'
    versions = {'mimic': VERSION, 'demo': VERSION, 'synthetic': VERSION, 'expanded': EXPANDED}
    if (manifest['suite'] not in versions or manifest['version'] != versions[manifest['suite']] or manifest['split'] != 'development'
            or sha(path) != manifest['questions_sha256']):
        raise ValueError('Invalid release or changed questions')
    return manifest, {q['id']: q for q in read(path)}


def mimic_base():
    return os.environ.get('MIMIC_FHIR_BASE', 'http://127.0.0.1:8240/fhir')


def release_source(folder, manifest, chart):
    expected = manifest['snapshots'][chart]
    pin = expected['bundle_sha256']
    if manifest['suite'] == 'mimic':
        if not re.fullmatch(r'case-[0-9]+', chart):
            raise ValueError('Invalid MIMIC chart')
        result = load_snapshot(folder.parent / chart / 'bundle.json', mimic_base(), pin)
    elif manifest['suite'] == 'expanded':
        from .view_expansion import DOC_BASE, DOC_CHART
        if chart == DOC_CHART:
            result = load_snapshot(folder / chart / 'bundle.json', DOC_BASE, pin)
        elif re.fullmatch(r'chart-[0-9]{3}', chart):
            result = load_snapshot(COHORT / chart / 'bundle.json', BASE, pin)
        else:
            raise ValueError('Unknown expanded chart')
    else:
        result = source(manifest['suite'], chart, pin)
    if snapshot_pin(*result) != expected:
        raise ValueError('Changed snapshot or public scope')
    return result


def review_item(folder, identity, run):
    """Score trace-level evidence overlap only. Keep empty targets and failures unscored."""
    manifest, items = candidates(folder)
    item = items[identity]
    expected = manifest['snapshots'][item['chart']]
    private = folder / 'private/references.json'
    if sha(private) != manifest['references_sha256']:
        raise ValueError('Changed references')
    reference = read(private)[identity]
    checked = review_directory(run)
    events = [json.loads(line) for line in (run / 'trace.jsonl').read_text().splitlines()]
    start = next((e for e in events if e['kind'] == 'started'), None)
    hosts = [e for e in events if e['kind'] == 'workspace_context']
    if (checked['trace_version'] != 3 or not start or start['question'] != item['question']
            or start['snapshot_sha256'] != expected['snapshot_sha256'] or start['scope'] != expected['scope']
            or len(hosts) > 1 or any(h.get('parent_run_id') or h.get('carried_sources')
                                    or h.get('bundle_sha256') != expected['bundle_sha256'] for h in hosts)):
        raise ValueError('Require a standalone v3 consultation on the pinned question and snapshot')
    result = events[-1]['result']
    report = dict(release=manifest['version'], manifest_sha256=sha(folder / 'manifest.json'), item=identity,
                  run=result['run_id'], status=result['status'], stop=result['stop_reason'],
                  profile_sha256=start['profile_sha256'], model=start['model']['model'],
                  clinical_score=None, evidence=None)
    if result['status'] != 'completed':
        return report

    attempts, results, observations, openings = {}, {}, {}, set()
    ever, last, reads, texts, last_texts = set(), set(), set(), set(), set()
    empty_view = False
    empty_searches = set()
    for event in events:
        kind = event['kind']
        if kind == 'tool_attempt':
            attempts[event['action']] = event['operation']
        elif kind == 'tool_result':
            results[event['action']] = event['result']
        elif kind == 'observation':
            observations[event['action']] = event
        elif kind == 'model_request' and contains_opening(event['payload'], start['opening_sha256']):
            payload = event['payload']
            messages = payload.get('messages', payload.get('input', []))
            opening = next(m['content'] for m in messages if m.get('role') == 'user'
                           and digest(m['content']) == start['opening_sha256'])
            if not opening.endswith('\nClinician question: ' + item['question']):
                raise ValueError('Opening differs from pinned clinician question')
            openings.add(event['call'])
        elif kind == 'model_response':
            last = {r['reference'] for r in start['initial_records']} if event['call'] in openings else set()
            last_texts = set()
            for action in event['observation_actions']:
                observation = observations[action]
                if observation['withheld']:
                    continue
                refs = {r['reference'] for r in observation['represented'] or []}
                last.update(refs)
                if not start['builtin_renderer']:
                    continue
                result_body = results[action]
                page = result_body.get('view', {})
                if page.get('name') == item['task'] and page.get('total') == 0:
                    empty_view = True
                if attempts[action] == 'fhir_read':
                    reads.update(refs)
                # Both search and read can deliver decoded text. A directory cannot.
                # Require the exact JSON string in the acknowledged observation.
                content = observation['observation']['content']
                # This proves only the scoped query reported zero matches. Filters
                # can exclude relevant records. Keep the action for manual inspection.
                bundle = result_body.get('fhir', {})
                if (attempts[action] == 'fhir_search' and bundle.get('type') == 'searchset'
                        and bundle.get('total') == 0 and not bundle.get('entry')
                        and re.search(r'"total"\s*:\s*0\b', content)):
                    empty_searches.add(action)
                for attachment in decoded_attachments(result_body.get('fhir', {})):
                    text = attachment['text']
                    if text and attachment['resource'] in refs and json.dumps(text, ensure_ascii=False) in content:
                        last_texts.add(attachment['resource'])
            ever.update(last)
            texts.update(last_texts)

    if 1 not in openings:
        raise ValueError('The first returned request lacks the pinned clinician question')
    citations = result['citations']
    cited = {key.partition('/_history/')[0] for key, origin in citations.items()
             if origin in ('initial', 'retrieved', 'carried', 'earlier_only', 'directory_only', 'view_only')}
    anchors, inventory = set(reference['anchors']), set(reference['inventory'])
    scripted = start['model']['model'] == 'scripted-view-navigation'
    evidence = dict(anchor_count=len(anchors), represented=sorted(anchors & ever),
                    in_answer_request=sorted(anchors & last), cited=sorted(anchors & cited),
                    reference_citation_recall=len(anchors & cited) / len(anchors) if anchors and not scripted else None,
                    inventory_count=len(inventory), inventory_represented=len(inventory & ever),
                    empty_view_delivered=empty_view, direct_reads=sorted(inventory & reads),
                    inline_text_delivered=sorted(inventory & texts), inline_text_in_answer_request=sorted(inventory & last_texts),
                    limitations=result['limitations'])
    report['evidence'] = evidence
    if empty_searches:
        evidence['empty_search_actions'] = sorted(empty_searches)
    if manifest['version'] == EXPANDED and item['task'] == 'documentation':
        # The expanded release requires exactly one readable attachment per
        # resource. Content coverage and directory coverage have different units.
        bodies = {ref: fields['inline_text'][0]['sha256']
                  for ref, fields in reference['source_fields'].items()}
        targets = {bodies[r] for r in anchors}
        delivered = {bodies[r] for r in inventory & texts}
        final = {bodies[r] for r in inventory & last_texts}
        evidence['distinct_text'] = dict(targets=len(targets), delivered=len(targets & delivered),
                                         in_answer_request=len(targets & final),
                                         other_texts_delivered=len(delivered - targets))
    if scripted:
        expected_text = {ref for ref, fields in reference['source_fields'].items() if fields.get('inline_text')}
        report['navigation_verified'] = (inventory <= ever if inventory else empty_view) and expected_text <= texts
    else:
        report['manual_review'] = dict(reference=reference, checks={check: None for check in reference['checks']},
                                       reviewer=None, notes=None, trace_sha256=sha(run / 'trace.jsonl'))
    return report


class NavigationScript:
    """Read each visible page and open directory entries. No reference access or clinical inference."""
    def __init__(self, task):
        self.task = task
        self.offset = 0
        self.documents = []
        self.call = 0

    def complete(self, payload, timeout):
        if self.call and self.offset is not None:
            lines = payload['messages'][-1]['content'].splitlines()
            header = json.loads(next(line for line in lines if line.startswith('{')))
            if header['name'] != self.task or header['offset'] != self.offset:
                raise ValueError('Unexpected page')
            self.offset = header['next_offset']
            if self.task == 'documentation':
                self.documents.extend(match[1] for line in lines
                                      if (match := re.match(r'^\[((?:DiagnosticReport|DocumentReference)/[\w.-]+)\]', line)))
        if self.offset is not None:
            name, args = 'clinical_view', dict(view=self.task, offset=self.offset)
        elif self.documents:
            kind, identity = self.documents.pop(0).split('/')
            name, args = 'fhir_read', dict(resource_type=kind, id=identity)
        else:
            return {'choices': [{'message': {'role': 'assistant', 'content': 'Scripted navigation only.'}}]}
        self.call += 1
        call = dict(id=f'call-{self.call}', type='function', function=dict(name=name, arguments=json.dumps(args)))
        return {'choices': [{'message': dict(role='assistant', content=None, tool_calls=[call])}]}


def exercise(folder, destination):
    """Run all candidate questions before loading references for separate offline review."""
    manifest, items = candidates(folder)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    synthetic = manifest['suite'] == 'synthetic'
    engine = ConsultationEngine(Profile.load(ROOT / 'config/shared-views.json'),
                                transport='inprocess' if synthetic else 'stdio')
    directories = {}
    for identity, item in items.items():
        chart = item['chart']
        access, digest = release_source(folder, manifest, chart)
        if synthetic:
            def read_fixture(url, timeout):
                ref = urlsplit(url).path.removeprefix('/fhir/')
                return 200, access.expected[ref]
            access.transport = read_fixture
        log = RunLog(destination)
        log.emit('workspace_context', bundle_sha256=digest, case_id=chart, clinical_score=None)
        engine.run(access, ModelConfig(model='scripted-view-navigation'), item['question'], log,
                   model=NavigationScript(item['task']))
        directories[identity] = log.directory
    reports = [review_item(folder, key, path) for key, path in directories.items()]
    write(destination / 'review.json', reports)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    build_cmd = commands.add_parser('build')
    build_cmd.add_argument('--suite', choices=['synthetic', 'demo', 'expanded'], required=True)
    commands.add_parser('publish-documents').add_argument('folder', type=Path)
    build_cmd.add_argument('--out', type=Path, required=True)
    for name in ('question', 'review', 'exercise'):
        sub = commands.add_parser(name)
        sub.add_argument('folder', type=Path)
        if name != 'exercise':
            sub.add_argument('item')
        if name == 'review':
            sub.add_argument('run', type=Path)
        if name == 'exercise':
            sub.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.action == 'publish-documents':
        from .view_expansion import publish_documents
        publish_documents(args.folder)
        print('Verified the isolated retrospective chart on port 8218.')
    elif args.action == 'build':
        print(f'Built {build(args.suite, args.out)} development items in {args.out}')
    elif args.action == 'question':
        print(candidates(args.folder)[1][args.item]['question'])
    elif args.action == 'review':
        print(json.dumps(review_item(args.folder, args.item, args.run), indent=2))
    else:
        destination = args.out or ROOT / 'runs/view-exercises' / str(uuid.uuid4())
        reports = exercise(args.folder, destination)
        verified = sum(r.get('navigation_verified', False) for r in reports)
        print(f'{verified}/{len(reports)} scripted navigation checks passed. Private review in {destination}')
        return int(verified != len(reports))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
