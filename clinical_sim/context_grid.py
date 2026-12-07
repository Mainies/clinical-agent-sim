"""Run a development comparison on explicitly selected MIMIC demo questions."""
import argparse
from dataclasses import asdict, replace
from itertools import product
import json
from pathlib import Path
import random
import re
import uuid

from .agent import ModelConfig, RunLog
from .graph_runner import ConsultationEngine
from .harness import Profile
from .snapshot import load_snapshot
from .trace_review import review_directory

ROOT = Path(__file__).resolve().parents[1]
COHORT = ROOT / 'outputs/ehr-fhir-r4/v0.1-source-only'
ARMS = tuple(product(('bytes', 'usage'), ('compact', 'clinical_list'), ('off', 'coverage', 'mask')))


class FixedRoute:
    """Exercise the same read sequence. No synthetic usage or clinical answer."""
    def __init__(self, patient):
        self.patient = patient
        self.step = 0

    def complete(self, payload, timeout):
        self.step += 1
        message = {'role': 'assistant', 'content': 'Scripted retrieval only.'}
        if payload.get('tools') and self.step <= 5:
            name = 'fhir_search'
            params = {'patient': self.patient, '_count': '10'}
            args = {'resource_type': 'Observation', 'params': params}
            if self.step <= 2:
                params['code'] = ('ed_vitals_charttime_only', 'triage')[self.step - 1]
            elif self.step == 3:
                args['resource_type'] = 'MedicationAdministration'
            else:
                name = 'fhir_next_page'
                links = re.findall(r'"relation"\s*:\s*"next"\s*,\s*"url"\s*:\s*"([^"]+)"',
                                   payload['messages'][-1]['content'])
                if len(links) != 1:
                    raise ValueError('Expected a visible next page')
                args = {'url': links[0]}
            message.update(content=None, tool_calls=[dict(id=str(self.step), type='function',
                           function=dict(name=name, arguments=json.dumps(args)))])
        return {'choices': [{'message': message}]}


def reference_sets(chart):
    """Development-only source overlap. Run after inference, outside the candidate."""
    medications, targets, triage = set(), set(), set()
    for ref, record in chart.expected.items():
        if record['resourceType'] == 'Observation' and any(
                c.get('code') == 'triage' for c in record.get('code', {}).get('coding', [])):
            triage.add(ref)
        if record['resourceType'] != 'MedicationAdministration':
            continue
        medications.add(ref)
        for ext in record.get('extension', []):
            if ext['url'].endswith('/source-row'):
                row = json.loads(ext['valueString'])
                if str(row.get('event_txt', '')).lower().startswith('not given'):
                    targets.add(ref)
    return medications, targets, triage


def metrics(directory, references, live):
    """Post-run source overlap only. A cited reference can still support an incorrect claim."""
    medications, targets, triage = references
    checked = review_directory(directory)
    events = [json.loads(line) for line in (directory / 'trace.jsonl').read_text().splitlines()]
    result = events[-1]['result']
    responses = [e for e in events if e['kind'] == 'model_response']
    inputs = [(e.get('usage') or {}).get('input_tokens') for e in responses]
    measured = bool(inputs) and all(type(n) is int for n in inputs)
    observations = {e['action']: {r['reference'] for r in e['represented'] or []}
                    for e in events if e['kind'] == 'observation'}

    def visible(calls):
        return {ref for e in calls for a in e['observation_actions'] for ref in observations[a]}

    cited = {key.partition('/_history/')[0] for key, origin in result.get('citations', {}).items()
             if origin in ('retrieved', 'initial', 'carried', 'earlier_only')}
    audit = checked.get('audit') or {}
    completed = result['status'] == 'completed'
    ever, last = visible(responses), visible(responses[-1:])
    return dict(run=directory.name, status=result['status'], stop=result['stop_reason'],
                targets=len(targets), delivered=len(targets & ever), last=len(targets & last),
                administrations=len(medications), administrations_seen=len(medications & ever),
                triage_last=len(triage & last), triage_total=len(triage),
                triage_cited=len(triage & cited) if completed and live else None,
                cited_last=len(targets & cited & last) if completed and live else None,
                cited=len(targets & cited) if completed and live else None,
                actions=result['actions'], calls=result['model_calls'],
                recalls=audit.get('recalled_actions', 0), issues=audit.get('issues', {}),
                peak=max(inputs) if measured else None, total=sum(inputs) if measured else None,
                seconds=result['elapsed_seconds'])


def run(args):
    tasks = json.loads((ROOT / 'config/harness_cases_v1.json').read_text())['tasks']
    task = next(t for t in tasks if t['chart'] == args.chart)
    bundle = COHORT / args.chart / 'bundle.json'
    base = Profile.load(ROOT / 'config/compact.json')
    if args.limit:
        base = replace(base, limits=replace(base.limits, context_initial=min(args.limit, base.limits.context_initial),
                                           context_max=args.limit))
    config = ModelConfig(model='scripted')
    if args.live:
        key = next(line.split('=', 1)[1].strip().strip('"\'') for line in args.env_file.read_text().splitlines()
                   if line.strip().startswith('OPENAI_API_KEY='))
        config = ModelConfig(api_key=key)
        config.validate()
    elif args.chart != 'chart-126':
        raise ValueError('Fixed route requires chart-126')
    folder = args.runs / str(uuid.uuid4())
    folder.mkdir(mode=0o700, parents=True)
    print(folder, flush=True)
    rng = random.Random(args.seed)
    arms = [arm for arm in ARMS if not args.arm or '/'.join(arm) in args.arm]
    pinned = None
    for repeat in range(args.repeats):
        rng.shuffle(arms)
        for accounting, renderer, memory in arms:
            profile = replace(base, accounting=accounting, renderer=renderer, memory=memory)
            chart, pinned = load_snapshot(bundle, args.fhir_base, pinned)
            log = RunLog(folder)
            (log.directory / 'profile.json').write_text(json.dumps(asdict(profile), indent=2))
            log.emit('workspace_context', case_id=args.chart, bundle_sha256=pinned, clinical_score=None)
            model = None if args.live else FixedRoute(chart.patient_ref)
            ConsultationEngine(profile).run(chart, config, task['question'], log, model=model)
            row = dict(chart=args.chart, model=config.model, repeat=repeat, seed=args.seed,
                       arm='/'.join((accounting, renderer, memory)), limit=profile.limits.context_max,
                       **metrics(log.directory, reference_sets(chart), args.live))
            with (folder / 'results.jsonl').open('a') as out:
                print(json.dumps(row), file=out)
            print(json.dumps(row), flush=True)
            if row['status'] == 'infrastructure_failure' and row['calls'] <= 1:
                raise RuntimeError('Initial infrastructure failure. Check local services or credentials.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Send selected demo evidence to OpenAI Luna')
    parser.add_argument('--env-file', type=Path, default=ROOT / '.env')
    parser.add_argument('--chart', choices=['chart-126', 'chart-115'], default='chart-126')
    parser.add_argument('--runs', type=Path, default=ROOT / 'runs/context-grid')
    parser.add_argument('--fhir-base', default='http://127.0.0.1:8088/fhir')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--arm', action='append', choices=['/'.join(arm) for arm in ARMS])
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('Use at least one repeat')
    run(args)


if __name__ == '__main__':
    main()
