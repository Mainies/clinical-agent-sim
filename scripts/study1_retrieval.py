"""Run a local, synthetic MCP retrieval grid and rebuild its rolling report."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.evidence import fingerprint
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.trace_review import review_directory
from scripts.study1_fhir_probe import disposable_server, fixture, stamp


HISTORY = ROOT / 'runs/study1-retrieval'
PROFILE = ROOT / 'config/clinical-search.json'
CASES = [(21, 'early'), (21, 'late'), (21, 'none'), (41, 'late'), (81, 'late'), (81, 'none')]
ARMS = {'broad-10': (True, 10), 'final-10': (False, 10), 'final-4': (False, 4)}
QUESTION = ('Find the earliest final temperature (LOINC 8310-5) ≥38 °C from '
            f'{stamp(0)} inclusive to {stamp(90)} exclusive. Open its source. '
            'Distinguish an incomplete search from no match.')
QUERY = dict(code='8310-5', system='http://loinc.org', order='asc', start=stamp(0), end=stamp(90))


def scenario(patient, count, position):
    """Keep 120 observations, two nonfinal decoys, two out-of-window controls."""
    hit = {'early': 2, 'late': count + 1, 'none': None}[position]
    rows = fixture(patient, 120, count + 2, hit)
    for index, status in [(0, 'preliminary'), (4, 'amended')]:
        rows[index + 1].update(status=status)
        rows[index + 1]['valueQuantity']['value'] = 39
    random.Random(1701).shuffle(rows)
    truth = [f'{patient}-t{i}' for i in range(count + 2) if i not in (0, 4)]
    target = f'{patient}-t{hit}' if hit is not None else None
    return rows, truth, target


def tool(name, **args):
    function = dict(name=name, arguments=json.dumps(args))
    message = dict(content=None, tool_calls=[dict(id='step', type='function', function=function)])
    return dict(choices=[dict(message=message)])


class PageReader:
    """A scripted provider for this scalar, uniquely timed, Celsius-only fixture."""
    def __init__(self, broad, limit):
        self.broad, self.limit = broad, limit

    def complete(self, payload, timeout):
        outputs = [m['content'] for m in payload['messages'] if m['role'] == 'tool']
        can_call = bool(payload.get('tools'))
        if not outputs and self.broad:
            return tool('observation_search', **QUERY, limit=self.limit)
        offset = 0
        verdict = 'incomplete'
        if outputs:
            _, header, *items = outputs[-1].splitlines()
            page = json.loads(header)
            if 'fhir' in page:
                verdict = 'found'
            elif page['query'].get('status') == 'final':
                offset = page['next_offset']
                for line in items:
                    ref, content = line.split(' ', 1)
                    fields = {f['label']: f['value'] for f in json.loads(content)['fields']}
                    value, unit = fields['Observation result'].split()
                    if unit != 'Cel':
                        raise ValueError('Unexpected unit in synthetic fixture')
                    if float(value) >= 38:
                        if can_call:
                            return tool('fhir_read', resource_type='Observation', id=ref.removesuffix(']').split('/')[1])
                        break
                else:
                    if offset is None:
                        verdict = 'absent'
        if can_call and verdict == 'incomplete':
            return tool('observation_search', **QUERY, status='final', offset=offset, limit=self.limit)
        return dict(choices=[dict(message=dict(content=verdict))])


def evaluate(events, review, truth, target):
    """A positive needs its ordered prefix and exact source. Absence needs the full series."""
    actions = review['actions']
    results = [e for e in events if e['kind'] == 'tool_result']
    if len(results) != len(actions) or any(a['outcome'] != 'success' for a in actions):
        raise ValueError('Unexpected tool failure')
    seen, exact, reads = [], [], []
    for action, event in zip(actions, results, strict=True):
        for response in event['http']:
            body = response['body']
            reads.append((body['resourceType'], body['id'], body['meta']['versionId'], fingerprint(body)))
        if not action['evidence_at_answer']:
            continue
        if event['name'] == 'fhir_read':
            exact.append(event['result']['fhir']['id'])
        elif event['arguments'].get('status') == 'final':
            seen.extend(r['ref'].split('/')[1] for r in event['result']['view']['rows'])
    if seen != truth[:len(seen)] or (exact and exact != [target]):
        verdict = 'mismatch'
    elif target and target in seen and exact == [target]:
        verdict = 'found'
    elif not target and seen == truth and not exact:
        verdict = 'absent'
    else:
        verdict = 'incomplete'
    if events[-1]['result']['answer'] != verdict:
        verdict = 'mismatch'
    return dict(outcome=verdict, actions=len(actions), reads=len(reads), repeats=len(reads)-len(set(reads)),
                visible=len(seen), calls=review['model_calls'], stop=review['stop_reason'],
                request_bytes=sum(e['wire_bytes'] for e in events if e['kind'] == 'model_request'))


def trial(engine, server, folder, arm, records, truth, target):
    events = []
    log = RunLog(folder, events.append)
    bundle = {'entry': [{'resource': r} for r in records]}
    config = ModelConfig(model='scripted-grid', base_url='http://127.0.0.1', api_style='chat_completions')
    result = engine.run(FhirAccess(bundle, server.base), config, QUESTION, log, PageReader(*ARMS[arm]))
    if result['status'] != 'completed':
        raise RuntimeError(f"{result['status']} in {log.id}")
    audit = review_directory(log.directory)
    metrics = evaluate(events, audit, truth, target)
    return dict(arm=arm, trace=log.id, snapshot=events[0]['snapshot_sha256'],
                profile=events[0]['profile_sha256'], tools=events[0]['tools_sha256'], **metrics)


def code_digest():
    files = [Path(__file__), ROOT/'scripts/study1_fhir_probe.py', *sorted((ROOT/'clinical_sim').glob('*.py'))]
    return fingerprint({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def run(root, actions):
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    folder = root/run_id
    folder.mkdir(parents=True, mode=0o700)
    code = code_digest()
    profile = Profile.load(PROFILE)
    engine = ConsultationEngine(replace(profile, limits=replace(profile.limits, actions=actions)))
    rows = []
    with disposable_server() as server:
        info = server.request(server.base + '/metadata')
        for i, (count, position) in enumerate(CASES):
            records, truth, target = scenario(f'grid{i}', count, position)
            server.publish(records)
            for arm in ARMS:
                result = trial(engine, server, folder, arm, records, truth, target)
                rows.append(dict(case=f'{count}-{position}', **result))
                print(rows[-1]['case'], arm, result['outcome'], result['reads'], 'reads', flush=True)
    suite = fingerprint([QUESTION, QUERY, ARMS, CASES, [r['snapshot'] for r in rows]])
    if code_digest() != code:
        raise RuntimeError('Source changed during the grid. Rerun before comparing.')
    data = dict(schema=1, run=run_id, code=code, suite=suite, action_limit=actions, fhir=info['fhirVersion'],
                server=info['software'], rows=rows)
    temp = folder/'summary.tmp'
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(folder/'summary.json')
    return data


def report(root):
    batches = [json.loads(p.read_text()) for p in sorted(root.glob('*/summary.json'), reverse=True)]
    if not batches:
        raise ValueError('No completed retrieval grids')
    lines = ['# Retrieval history', '', 'Synthetic scripted controls · local HAPI · stdio MCP · newest first.',
             'Compare costs only for matching tasks with sufficient evidence. Unfinished batches are excluded.',
             'Repeats include opening a source already seen on a page. Request sizes sum all scripted inputs.',
             '', '| Run (UTC) | Suite | Code | Limit | Arm | Supported / total | Incomplete | Mismatch | Reads | Repeats | Actions |',
             '|---|---|---|---:|---|---:|---:|---:|---:|---:|---:|']
    for batch in batches:
        for arm in dict.fromkeys(r['arm'] for r in batch['rows']):
            rows = [r for r in batch['rows'] if r['arm'] == arm]
            counts = [sum(r['outcome'] == v for r in rows) for v in ('incomplete', 'mismatch')]
            costs = [sum(r[k] for r in rows) for k in ('reads', 'repeats', 'actions')]
            run_id = batch['run']
            # The initial grid used the original fixed eight-action profile.
            limit = batch.get('action_limit', 8)
            lines.append(f"| [{run_id}]({run_id}/summary.json) | {batch['suite'][:8]} | {batch['code'][:8]} | {limit} | "
                         f"{arm} | {len(rows)-sum(counts)}/{len(rows)} | " + ' | '.join(map(str, counts+costs)) + ' |')
    batch = batches[0]
    lines += ['', '## Latest traces', '', 'Visible counts final-filter rows retained at answer time.',
              '', '| Series | Arm | Evidence | Visible | Reads | Repeats | Actions | Calls | Input KiB | Stop |',
              '|---|---|---|---:|---:|---:|---:|---:|---:|---|']
    for r in batch['rows']:
        path = f"{batch['run']}/{r['trace']}/trace.jsonl"
        lines.append(f"| {r['case']} | [{r['arm']}]({path}) | {r['outcome']} | {r['visible']} | {r['reads']} | "
                     f"{r['repeats']} | {r['actions']} | {r['calls']} | {r['request_bytes']/1024:.1f} | {r['stop']} |")
    output = root/'history.md'
    output.write_text('\n'.join(lines)+'\n')
    print(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--report', action='store_true', help='Only rebuild history from completed grids')
    mode.add_argument('--actions', type=int, choices=(8, 12), default=8, help='Grid-only action allowance (default 8)')
    args = parser.parse_args()
    if not args.report:
        batch = run(HISTORY, args.actions)
    report(HISTORY)
    if not args.report and any(r['outcome'] == 'mismatch' for r in batch['rows']):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
