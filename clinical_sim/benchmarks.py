"""Launch pinned native benchmark drivers with local MedGemma 2."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

from . import medgemma

ROOT = Path(__file__).resolve().parents[2]
PINS = {
    'medagentbench': ('stanfordmlgroup/MedAgentBench', '99260117137b09f04837a8c18d18a1107efa55ae'),
    'clinseek': ('UCSC-VLAA/ClinSeekAgent', 'dd6d2460215fa289402f3329709a0647fdf7d0aa'),
}
GRADER = 'src/server/tasks/medagentbench/refsol.py'


def checkout(root, name, fetch=False):
    project, revision = PINS[name]
    repo = root / 'benchmarks' / project.split('/')[-1]
    if fetch and not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
            stage = Path(tmp) / 'checkout'
            subprocess.run(['git', 'init', str(stage)], check=True)
            for args in (['remote', 'add', 'origin', 'https://github.com/' + project + '.git'],
                         ['fetch', '--depth', '1', 'origin', revision],
                         ['checkout', '--detach', revision]):
                subprocess.run(['git', *args], cwd=stage, check=True)
            stage.rename(repo)
    if not (repo / '.git').exists():
        raise ValueError(f'Missing {repo}. Run fetch first.')
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    if head != revision or subprocess.call(['git', 'diff', '--quiet', 'HEAD'], cwd=repo):
        raise ValueError(f'{repo} differs from pinned revision {revision}')
    return repo


def assignment(out):
    name, task = 'medgemma2', 'medagentbench-std'
    params = dict(name=name, url=medgemma.BASE + '/chat/completions',
                  headers={'Content-Type': 'application/json'},
                  body=dict(model=medgemma.MODEL, temperature=0, max_tokens=2048),
                  prompter=dict(name='role_content_dict', args=dict(agent_role='assistant')),
                  return_format='{response[choices][0][message][content]}')
    return dict(definition=dict(
        agent={name: dict(module='src.client.agents.HTTPAgent', parameters=params)},
        task={task: dict(module='src.client.TaskClient',
                         parameters=dict(controller_address='http://localhost:5000/api'))}),
        concurrency=dict(agent={name: 1}, task={task: 1}),
        assignments=[dict(agent=name, task=task)], output=str(out / 'results'))


def clinseek_env(manifest, out, python):
    return dict(BACKEND='vllm', MODEL_NAME_OR_PATH=medgemma.MODEL, VLLM_BASE_URL=medgemma.BASE,
                VLLM_API_KEY='EMPTY', PYTHON_BIN=python, DATA_PATH=str(manifest),
                OUTPUT_DIR=str(out / 'results'), EHR_MCP_URL='http://127.0.0.1:5003/mcp',
                RETRIEVAL_MODE='agentic', MAX_CONCURRENCY='1', RUNS_PER_QUESTION='1',
                ENABLE_BROWSER='0', ENABLE_THINKING='0', MAX_ROUNDS='200', MAX_TOKENS='8192',
                MAX_TOOL_RESULT_CHARS='100000', TEMPERATURE='0.0')


def inputs(root, repo, name):
    if name == 'medagentbench':
        return [repo / GRADER, repo / 'data/medagentbench/test_data_v2.json',
                repo / 'data/medagentbench/funcs_v1.json']
    return [root / 'data/benchmarks/clinseek/text/ClinSeek-Bench_text.json']


def run(root, name, python, revision, limit=None):
    repo = checkout(root, name)
    files = inputs(root, repo, name)
    for path in files:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'Missing or empty input: {path}')
    med = name == 'medagentbench'
    if med:
        try:
            compile(files[0].read_bytes(), GRADER, 'exec')
        except SyntaxError as exc:
            raise ValueError('Expected the Stanford Python grader. Check for a saved HTML page.') from exc
    else:
        rows = json.loads(files[0].read_text())
        if not isinstance(rows, list) or not rows:
            raise ValueError('Expected a nonempty ClinSeek text manifest')
        rows = rows[:limit]
        db = files[0].parents[1] / 'ehr_bench/database'
        subjects = {str(row['subject_id']) for row in rows}
        if any(not sid.isdecimal() for sid in subjects):
            raise ValueError('Invalid ClinSeek subject identifier')
        missing = sum(not (db / f'patient_{sid}.db').is_file() for sid in subjects)
        if missing:
            raise ValueError(f'Missing {missing} required patient databases under {db}')
    for port in ([8080, 5000] if med else [5003]):
        with socket.create_connection(('127.0.0.1', port), timeout=3):
            pass
    medgemma.probe(tools=not med)
    parent = root / 'runs' / name
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix='medgemma2-', dir=parent))
    print(out, flush=True)
    env = dict(os.environ, NO_PROXY='localhost,127.0.0.1', no_proxy='localhost,127.0.0.1',
               PYTHON_DOTENV_DISABLED='1')
    for key in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CLINICAL_MODEL_API_KEY'):
        env.pop(key, None)
    if med:
        settings = assignment(out)
        path = out / 'assignment.json'
        path.write_text(json.dumps(settings, indent=2))
        command = [python, '-m', 'src.assigner', '--config', str(path)]
    else:
        manifest = files[0]
        if limit:
            manifest = out / 'pilot.json'
            manifest.write_text(json.dumps(rows))
            files.append(manifest)
        settings = clinseek_env(manifest, out, python)
        env.update(settings)
        command = ['bash', 'scripts/run_text_eval.sh', '--disable_browser']
    record = dict(benchmark=name, protocol='native-driver-pilot' if limit else 'native-driver', upstream=PINS[name][1],
                  model=medgemma.MODEL, checkpoint_revision_declared=revision,
                  started=datetime.now(timezone.utc).isoformat(), command=command, settings=settings,
                  inputs={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                  status='interrupted_or_running', clinical_score=None)
    log = out / 'launch.json'
    log.write_text(json.dumps(record, indent=2))
    result = subprocess.run(command, cwd=repo, env=env)
    record.update(status='driver_exited_review_required' if not result.returncode else 'driver_failed',
                  exit_code=result.returncode, ended=datetime.now(timezone.utc).isoformat())
    log.write_text(json.dumps(record, indent=2))
    return result.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['fetch', 'status', 'probe', *PINS])
    parser.add_argument('--root', type=Path, default=ROOT, help='Parent of benchmarks/, data/ and runs/')
    parser.add_argument('--python', default=sys.executable, help='Native driver Python executable')
    parser.add_argument('--revision', help='Actual local checkpoint revision, recorded as supplied')
    parser.add_argument('--limit', type=int, help='ClinSeek engineering pilot on the first N manifest rows')
    args = parser.parse_args(argv)
    if args.limit is not None and (args.action != 'clinseek' or args.limit < 1):
        parser.error('--limit requires clinseek and a positive count')
    root = args.root.resolve()
    try:
        if args.action == 'probe':
            failed = False
            for tools, label in ((False, 'Text'), (True, 'Structured call and tools-off answer')):
                try:
                    medgemma.probe(tools=tools)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    print(f'{label} failed: {exc}', flush=True)
                    failed = True
                else:
                    print(f'{label} passed', flush=True)
            return int(failed)
        if args.action in PINS:
            if not args.revision or not args.revision.strip():
                parser.error('Supply the served checkpoint --revision')
            return run(root, args.action, os.path.abspath(args.python), args.revision, args.limit)
        missing = False
        for name in PINS:
            repo = checkout(root, name, args.action == 'fetch')
            print(name, PINS[name][1], repo)
            if args.action == 'status':
                for path in inputs(root, repo, name):
                    ok = path.is_file() and path.stat().st_size > 0
                    print('present' if ok else 'missing', path)
                    missing |= not ok
        return int(missing)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Benchmark setup failed: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
