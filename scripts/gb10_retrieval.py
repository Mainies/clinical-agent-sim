"""Serial, local GB10 retrieval experiment. No patient or hosted-provider inputs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from clinical_sim.evidence import fingerprint
from clinical_sim.fhir_access import InfrastructureError
from scripts import gb10_retrieval_fixed as fixed
from scripts.gb10_retrieval_trial import ARMS, MAX_NEW_TOKENS, local_model, measure, retrieval_profile, run_cell
from scripts.gb10_server import MODELS, managed_service, preflight
from scripts.study1_fhir_probe import WAR, disposable_server
from scripts.study1_retrieval import CASES, PROFILE, QUESTION, ROOT, code_digest, scenario

WAR_SHA = 'cec623d1a1b74b205dba0edb8b5009733949db750fcb4b14dbc148fa9648415d'


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as temp:
        temp.write(text)
    Path(temp.name).replace(path)


def load(path):
    return json.loads(path.read_text())


def verify_war():
    with WAR.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != WAR_SHA:
            raise ValueError('HAPI WAR checksum mismatch')


def configuration(root, sizes):
    paths = preflight(root, [MODELS[size] for size in sizes])
    files = [PROFILE, ROOT/'requirements.lock.txt', ROOT/'scripts/serve_medgemma.sh',
             ROOT/'scripts/gb10_server.py', ROOT/'scripts/retrieval_conditions.py',
             *sorted((ROOT/'scripts').glob('gb10_retrieval*.py'))]
    return dict(models={s: dict(id=MODELS[s], revision=paths[MODELS[s]].name) for s in sizes},
                image=(root/'.gb10/vllm.image').read_text().strip(),
                context=retrieval_profile().limits.context_max, max_new_tokens=MAX_NEW_TOKENS, dtype='bfloat16',
                temperature=0, thinking=False, war=WAR_SHA, engine=code_digest(),
                files={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def design(pilot):
    charts = list(fixed.PARTIAL) if pilot else list(range(len(CASES)))
    # Rotate which condition runs first, with identical schedules on each checkpoint.
    live = [dict(chart=i, arm=arm) for i in charts for arm in ARMS[i % len(ARMS):] + ARMS[:i % len(ARMS)]]
    return dict(charts=charts, question=QUESTION, live=live, fixed=fixed.schedule(charts, 1 if pilot else 10))


def publish(server, charts):
    info = server.request(server.base + '/metadata')
    if not info['fhirVersion'].startswith('4.0.'):
        raise ValueError('Expected FHIR R4')
    for i in charts:
        server.publish(scenario(f'grid{i}', *CASES[i])[0])
    return dict(fhir=info['fhirVersion'], software=info['software'])


def capture_inputs(folder, charts, server):
    sources = {}
    for i in charts:
        source = fixed.capture(folder/'inputs'/str(i), i, server)
        save(folder/'inputs'/f'{i}.json', source)
        sources[str(i)] = fingerprint(source)
        print(f"Verified chart {i}, {fixed.VISIBLE[i]}/{CASES[i][0]} visible")
    return sources


def inputs(folder, plan):
    sources = {}
    for i in plan['charts']:
        source = load(folder/'inputs'/f'{i}.json')
        if fingerprint(source) != plan['inputs'][str(i)]:
            raise ValueError(f'Fixed evidence changed on chart {i}')
        sources[i] = source
    return sources


def live_path(folder, size, job):
    return folder/size/'live'/f"{job['chart']}-{job['arm']}"


def fixed_path(folder, size, job):
    return folder/size/'fixed'/'{contrast}-{chart}-{repeat}-{arm}.json'.format(**job)


def live_row(folder, size, directory, chart, arm, model_id, max_new_tokens):
    row = measure(directory, chart, arm, model_id, max_new_tokens=max_new_tokens)
    relative = directory.relative_to(folder)
    return dict(row, size=size, path=str(relative/'result.json'), events=str(relative/'trace.jsonl'))


def collect(folder, plan, sources, *, resuming=False, failures=None):
    """Rebuild results from primary records, including after a stopped process."""
    live, answers = [], []
    max_new_tokens = plan.get('max_new_tokens')
    for size, metadata in plan['models'].items():
        model = local_model(metadata['id'])
        for job in plan['live']:
            base = live_path(folder, size, job)
            finished = []
            for directory in sorted(base.glob('*/')):
                if not (directory/'result.json').exists():
                    if resuming:
                        raise ValueError(f'Interrupted consultation at {directory}. Inspect before starting a new trial.')
                    continue
                row = live_row(folder, size, directory, **job, model_id=metadata['id'],
                               max_new_tokens=max_new_tokens)
                if row['status'] != 'infrastructure_failure':
                    finished.append(row)
                elif failures is not None:
                    failures.append(row['path'])
            if len(finished) > 1:
                raise ValueError(f'Duplicate consultation at {base}')
            live.extend(finished)
        for job in plan['fixed']:
            path = fixed_path(folder, size, job)
            if failures is not None:
                failures.extend(str(p.relative_to(folder)) for p in sorted(path.parent.glob(path.stem + '-*.failed')))
            if not path.exists():
                if resuming and path.with_suffix('.pending').exists():
                    raise ValueError(f'Unresolved request at {path}. Inspect before starting a new trial.')
                continue
            record = load(path)
            body = fixed.request(model, sources[job['chart']], job['arm'], max_new_tokens=max_new_tokens)
            if (record['request_sha256'] != fingerprint(body) or record['response'].get('model') != metadata['id']
                    or record['job'] != job):
                raise ValueError(f'Unexpected fixed response at {path}')
            answers.append(dict(job, size=size, path=str(path.relative_to(folder)),
                                status=fixed.status(record['response']), response=record['response']))
    return live, answers


def report(folder, plan):
    from scripts.gb10_retrieval_report import render
    failures = []
    live, answers = collect(folder, plan, inputs(folder, plan), failures=failures)
    text = render(plan, live, answers)
    if failures:
        text += '\n## Infrastructure failures\n\nExcluded from completed cells, including after a retry.\n\n'
        text += ''.join(f'- [{path}]({path})\n' for path in failures)
    save(folder/'report.md', text)
    print(f"{len(live)} consultations and {len(answers)} fixed responses. Review {folder/'report.md'}")


def execute(folder, plan, sources, server, launch):
    max_new_tokens = plan['max_new_tokens']
    live, answers = collect(folder, plan, sources, resuming=True)
    done = {row['path'] for row in answers}
    consultations = {(row['size'], row['chart'], row['arm']) for row in live}
    for size, metadata in plan['models'].items():
        jobs = [j for j in plan['live'] if (size, j['chart'], j['arm']) not in consultations]
        replays = [j for j in plan['fixed'] if str(fixed_path(folder, size, j).relative_to(folder)) not in done]
        if not jobs and not replays:
            continue
        model = local_model(metadata['id'])
        launch(ROOT, metadata['id'], context=plan['context'])
        for job in jobs:
            dest = live_path(folder, size, job)
            row = run_cell(dest, **job, model=model, fhir_base=server.base, max_new_tokens=max_new_tokens)
            print(size, dest.name, row['status'], row['stop'], f"{row['covered']}/{row['required']} required rows")
            if row['status'] == 'infrastructure_failure':
                raise RuntimeError(f'Unscored infrastructure failure. Inspect {dest} before resume.')
        for number, job in enumerate(replays, 1):
            body = fixed.request(model, sources[job['chart']], job['arm'], max_new_tokens=max_new_tokens)
            path = fixed_path(folder, size, job)
            path.parent.mkdir(parents=True, exist_ok=True)
            pending = path.with_suffix('.pending')
            pending.touch(exist_ok=False)
            try:
                result = fixed.complete(model, body)
            except InfrastructureError as error:
                # No usable provider reply. Retry only on explicit resume.
                failure = path.with_name(f'{path.stem}-{pending.stat().st_mtime_ns}.failed')
                save(failure, dict(job=job, error=str(error), status='infrastructure_failure'))
                pending.unlink()
                raise
            save(path, dict(result, job=job))
            pending.unlink()
            print(size, f'fixed {number}/{len(replays)}', path.stem, fixed.status(result['response']))


def run(root, folder, args):
    verify_war()
    resume = args.command == 'resume'
    with managed_service(root) as launch:
        if resume:
            plan = load(folder/'plan.json')
            current = configuration(root, plan['models'])
            expected = dict(current, **design(plan['pilot']), trial=folder.name, schema=1)
            if any(plan.get(k) != value for k, value in expected.items()):
                raise ValueError('Trial configuration changed. Restore the previous checkout or use a new trial.')
        else:
            sizes = list(MODELS) if args.size == 'both' else [args.size]
            plan = dict(configuration(root, sizes), **design(args.pilot), schema=1, trial=folder.name,
                        created=datetime.now(timezone.utc).isoformat(), pilot=args.pilot)
            folder.mkdir(parents=True, exist_ok=False)
        print(f"Context {plan['context']:,} tokens, up to {plan['max_new_tokens']:,} new tokens per model call")
        with disposable_server() as server:
            info = publish(server, plan['charts'])
            if not resume:
                plan.update(server=info, inputs=capture_inputs(folder, plan['charts'], server))
                save(folder/'plan.json', plan)
            elif plan['server'] != info:
                raise ValueError('FHIR server changed')
            sources = inputs(folder, plan)
            try:
                execute(folder, plan, sources, server, launch)
            finally:
                report(folder, plan)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT.parent)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('verify-war', 'verify-models', 'check'):
        commands.add_parser(name)
    trial = argparse.ArgumentParser(add_help=False)
    trial.add_argument('--trial', required=True)
    commands.add_parser('resume', parents=[trial])
    commands.add_parser('report', parents=[trial])
    command = commands.add_parser('run', parents=[trial])
    command.add_argument('--pilot', action='store_true', help='Three partial charts and one repeat per contrast')
    command.add_argument('--size', choices=[*MODELS, 'both'], default='both')
    args = parser.parse_args()
    root = args.root.resolve()
    if args.command == 'verify-war':
        verify_war()
    elif args.command == 'verify-models':
        configuration(root, MODELS)
    elif args.command == 'check':
        verify_war()
        with tempfile.TemporaryDirectory() as tmp, disposable_server() as server:
            charts = range(len(CASES))
            publish(server, charts)
            capture_inputs(Path(tmp), charts, server)
        print('Verified synthetic HAPI, MCP and replay. No model called.')
    else:
        if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}', args.trial):
            parser.error('Use a short trial name without path separators')
        folder = root/'runs/retrieval'/args.trial
        if args.command == 'report':
            report(folder, load(folder/'plan.json'))
        else:
            run(root, folder, args)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, InfrastructureError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
