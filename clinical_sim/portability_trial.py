"""Run a local scripted control or an explicitly requested Luna trial. Grade offline."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
from statistics import mean

from .agent import ModelConfig, RunLog
from .graph_runner import ConsultationEngine
from .harness import Profile
from .portability import ARMS, BASE, FIELDS, ROOT, check, normal, read, ref, release, sha, write
from .snapshot import load_snapshot
from .trace_review import review_directory
from .view_compare import luna_config, usage_total


class ScriptedReader:
    """Positive control reading the returned R4 search page. Never sees the private key."""
    def __init__(self, patient):
        self.patient = patient

    def complete(self, payload, timeout):
        pages = [m for m in payload['messages'] if m['role'] == 'tool']
        if not pages:
            args = dict(resource_type='Observation', params=dict(patient=self.patient, _count='10'))
            message = dict(role='assistant', content=None, tool_calls=[dict(
                id='read', type='function', function=dict(name='fhir_search', arguments=json.dumps(args)))])
            return dict(choices=[dict(finish_reason='tool_calls', message=message)])
        page = json.loads(pages[-1]['content'])['fhir']
        answer = {}
        names = {code: key for key, code in FIELDS.items()}
        for entry in page.get('entry', []):
            obs = entry['resource']
            for field in obs.get('component', [obs]):
                code = field['code']['coding'][0]['code']
                value = field.get('valueString', field.get('valueQuantity', {}).get('value'))
                if isinstance(value, float) and value.is_integer():
                    value = int(value)
                answer[names.get(code, code)] = dict(value=None if value is None else str(value),
                                                    source='['+ref(obs)+']')
        return dict(choices=[dict(finish_reason='stop', message=dict(role='assistant', content=json.dumps(answer)))])


def unique_object(items):
    check(len(dict(items)) == len(items), 'Duplicate answer key')
    return dict(items)


def grade(result, truth, sources):
    if result['status'] != 'completed':
        return None
    try:
        answer = json.loads(result['answer'], object_pairs_hook=unique_object)
        valid = isinstance(answer, dict) and answer.keys() == truth.keys() and all(
            isinstance(item, dict) and set(item) == {'value', 'source'}
            and (item['value'] is None or isinstance(item['value'], str))
            and isinstance(item['source'], str) for item in answer.values())
    except (ValueError, TypeError):
        valid = False
    scores = dict(format_valid=valid)
    for field, expected in truth.items():
        source = sources[field]
        scores[field] = valid and normal(answer[field]['value']) == normal(expected)
        scores[field+'_source'] = (valid and answer[field]['source'] == '['+source+']'
                                   and result['citations'].get(source) in ('retrieved', 'view_only'))
    scores['supported_exact'] = all(scores.values())
    return scores


def schedule(pairs):
    for index, pair in enumerate(pairs):
        for arm in (ARMS if index % 2 == 0 else ARMS[::-1]):
            yield pair['arms'][arm]['chart']


def run(folder, out, profile_name, key):
    cases = {c['id']: c for c in release(folder)}
    pairs = read(folder/'private/references.json')['pairs']
    question = read(folder/'questions.json')['question']
    if key:
        profile = Profile.load(ROOT/'config'/(profile_name+'.json'))
        config = luna_config(key)
        config.validate()
        mode = 'hosted'
    else:
        check(profile_name == 'raw_fhir', 'Scripted control requires raw_fhir')
        profile = replace(Profile.load(ROOT/'config/raw_fhir.json'), context_strategy='reserve_final')
        config = ModelConfig(model='scripted-control', api_key='unused')
        mode = 'scripted'
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    from .fhir_access import get_json
    status, capability = get_json(BASE+'/metadata')
    check(status == 200 and capability.get('fhirVersion') == '4.0.1', 'Expected R4 server')
    write(out/'capability.json', capability)
    write(out/'plan.json', dict(release=sha(folder/'release.json'), capability=sha(out/'capability.json'),
                               mode=mode, profile=asdict(profile), model=config.public(), charts=list(schedule(pairs))))
    engine = ConsultationEngine(profile, transport='stdio' if key else 'inprocess')
    for token in schedule(pairs):
        case = cases[token]
        access, pin = load_snapshot(folder/case['bundle'], BASE, case['bundle_sha256'])
        log = RunLog(out/token)
        log.emit('workspace_context', case_id=token, bundle_sha256=pin, clinical_score=None)
        result = engine.run(access, config, question, log, model=None if key else ScriptedReader(access.patient_ref))
        if result['status'] == 'infrastructure_failure':
            break


def summarise(rows, mode):
    by_pair = defaultdict(dict)
    arms = {}
    for arm in ARMS:
        subset = [r for r in rows if r['arm'] == arm]
        scored = [r for r in subset if r['scores'] is not None]
        for row in scored:
            by_pair[row['case']][arm] = row
        arms[arm] = dict(planned=len(subset), status=dict(Counter(r['status'] for r in subset)),
                         scored=len(scored),
                         all_sources_in_last_request=sum(r['all_sources_in_last_request'] for r in scored),
                         explicit_unknown=dict(scored=sum(r['missing_acuity'] for r in scored),
                             correct=sum(r['missing_acuity'] and r['scores']['acuity'] for r in scored)),
                         passed={k:sum(r['scores'][k] for r in scored)
                                                   for k in scored[0]['scores']} if scored else {})
    differences = defaultdict(list)
    outcomes = Counter()
    for pair in by_pair.values():
        if len(pair) != 2:
            continue
        a, b = (pair[k] for k in ARMS)
        x, y = (int(r['scores']['supported_exact']) for r in (a,b))
        differences[a['cluster']].append(y-x)
        outcomes[['neither','separate_only','panel_only','both'][2*x+y]] += 1
    return dict(mode=mode, arms=arms, complete_pairs=sum(outcomes.values()), paired_patients=len(differences),
                paired_outcomes=dict(outcomes), patient_mean_separate_minus_panel=(
                    mean(mean(v) for v in differences.values()) if differences else None))


def report(folder, out):
    cases = {c['id']: c for c in release(folder)}
    plan = read(out/'plan.json')
    pairs = read(folder/'private/references.json')['pairs']
    check(plan['release'] == sha(folder/'release.json') and plan['capability'] == sha(out/'capability.json')
          and plan['charts'] == list(schedule(pairs)), 'Trial inputs changed')
    question = read(folder/'questions.json')['question']
    rows = []
    for pair in pairs:
        for arm in ARMS:
            target = pair['arms'][arm]
            token = target['chart']
            row = dict(case=pair['case'], cluster=pair['cluster'], arm=arm, status='unrun', scores=None,
                       missing_acuity=pair['truth']['acuity'] is None)
            rows.append(row)
            logs = list((out/token).glob('*/trace.jsonl'))
            if not logs:
                continue
            path = logs[0]
            check(len(logs) == 1, 'Ambiguous trial run')
            replay = review_directory(path.parent)
            events = [json.loads(line) for line in path.read_text().splitlines()]
            check(events[0]['case_id'] == token and events[0]['bundle_sha256'] == cases[token]['bundle_sha256'],
                  'Wrong chart')
            start = next((e for e in events if e['kind'] == 'started'), None)
            result = events[-1]['result']
            if start or result['status'] == 'completed':
                case = cases[token]
                access, _ = load_snapshot(folder/case['bundle'], BASE, case['bundle_sha256'])
                snapshot = hashlib.sha256(json.dumps(access.expected, sort_keys=True).encode()).hexdigest()
                check(start and start['snapshot_sha256'] == snapshot and start['scope'] == access.snapshot_info
                      and start['question'] == question and start['profile'] == plan['profile']
                      and start['model'] == plan['model'], 'Trial configuration mismatch')
            delivered = {a['action'] for a in replay['actions']
                         if result['model_calls'] in a['response_calls'] and a['evidence_in_request']}
            represented = {r['reference'] for e in events
                           if e['kind'] == 'observation' and e['action'] in delivered
                           for r in e['represented']}
            row.update(all_sources_in_last_request=set(target['sources'].values()) <= represented,
                       run=path.parent.name, status=result['status'], actions=result['actions'],
                       http=sum(len(e.get('http', [])) for e in events if e['kind'] in ('tool_result','tool_failure')),
                       input_tokens=usage_total(events,'input_tokens','prompt_tokens'),
                       output_tokens=usage_total(events,'output_tokens','completion_tokens'),
                       seconds=result.get('elapsed_seconds'), scores=grade(result,pair['truth'],target['sources']))
    write(out/'private/rows.json', rows)
    summary = summarise(rows, plan['mode'])
    write(out/'summary.json', summary)
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['exercise','report','hosted'])
    parser.add_argument('folder', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--profile', choices=['raw_fhir','context-pilot','focused'], default='raw_fhir')
    parser.add_argument('--luna-env', type=Path)
    args = parser.parse_args()
    if (args.command == 'hosted') != bool(args.luna_env):
        parser.error('Only hosted requires --luna-env. It transmits the selected demo evidence to OpenAI.')
    if args.command != 'report':
        run(args.folder, args.out, args.profile, args.luna_env)
    report(args.folder, args.out)


if __name__ == '__main__':
    main()
