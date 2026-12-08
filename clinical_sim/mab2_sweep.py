"""Matched prompt and token-budget development sweep on one fixed interface."""
from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from .mab2 import PIN, adapt_prompt, calculate, check, run_arm, saved_episodes, schemas_for
from . import mab2_budget
from .mab2_compare import paired, read_results
from .mab2_mcp import session

# The first two cells differ only in the actual server context limit.
CELLS = (
    ('baseline', 16384, 1024, 'original'),
    ('a', 65536, 1024, 'original'),
    ('b', 65536, 4096, 'original'),
    ('c', 65536, 4096, 'serial-v1'),
    ('d', 65536, 1024, 'serial-v1'),
)
CONTRASTS = {'context': ('baseline','a'), 'output_original': ('a','b'),
             'prompt_4k': ('b','c'), 'prompt_1k': ('a','d'), 'output_serial': ('d','c')}

SERIAL = """Complete the requested task using the FHIR tools. You have eight turns including finish.
Return exactly one structured function call per turn. Follow its supplied schema, including
required fields, nesting and types. Keep required explanations brief. Wait for the result.
Match the patient against the supplied identifiers or demographics. Distinguish a search
identifier from a FHIR resource ID. Reuse the verified ID in the format each tool requires.
If a lookup is empty or ambiguous, check the filters and refine the search. Never guess an ID.
Use earlier results. Repeat a query only if needed. Perform only requested actions whose
conditions are met. Create calls record simulated proposals and do not change the chart.
Use calculator for arithmetic (+, -, *, / and parentheses).
Submit with finish as soon as the task is complete. Supply a nonempty value list in the
requested order and types. Use numbers for numeric answers, ISO strings for dates and omit
units. Follow task-specific missing-value instructions. Never invent findings."""


def ensure_context(args, model, expected):
    """Never label a trial with a context limit inferred from an environment variable."""
    try:
        actual = model.context_limit()
    except (ConnectionError, OSError):
        actual = None
    if actual != expected and args.manage_server:
        if args.port != 8000 or args.model != 'google/medgemma-2-26B-A4B-it':
            raise ValueError('Managed sweep requires the standard GB10 model on port 8000')
        script = Path(__file__).resolve().parents[1] / 'scripts/gb10.sh'
        subprocess.run(['bash', str(script), 'serve'], check=True,
                       env=dict(os.environ, GB10_ROOT=str(args.root), MEDGEMMA_CONTEXT=str(expected)))
        actual = model.context_limit()
    if actual != expected:
        raise RuntimeError(f'Expected server max_model_len={expected}, received {actual}. '
                           'Use --manage-server for the dedicated GB10 launcher.')
    return actual


def labels():
    return [c[0] for c in (*CELLS, *mab2_budget.BUDGETS)]


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2))
    temporary.replace(path)


def sweep(args, model, prompt, selected, tools, grade, http):
    if args.resume and not args.budget:
        raise ValueError('--resume requires --budget')
    ids = [t['id'] for t in selected]
    source_hash = sha256(prompt.encode()).hexdigest()
    prompts = {'original': adapt_prompt(prompt), 'serial-v1': SERIAL}
    cells = [dict(id=k, context=c, output=n, prompt=p, thinking=False) for k,c,n,p in CELLS]
    contrasts = CONTRASTS
    if args.budget:
        cells = [dict(id=k, context=c, output=n, prompt='serial-v1', thinking=t)
                 for k,c,n,t in mab2_budget.BUDGETS]
        contrasts = mab2_budget.CONTRASTS
        model.timeout = 3600
    parent = args.resume or (args.root / 'runs/mab2' /
                             (datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ-') + uuid4().hex[:8]))
    if not args.resume:
        parent.mkdir(parents=True, mode=0o700)
    print('Sweep directory', parent, flush=True)
    plan = dict(version=2, interface=args.interface, suite=args.suite, model=args.model,
                upstream=PIN, tasks=ids, cells=cells, source_prompt_sha256=source_hash,
                task_sha256=sha256(json.dumps(selected, sort_keys=True).encode()).hexdigest(),
                prompt_sha256={k: sha256(v.encode()).hexdigest() for k,v in prompts.items()})
    transport = (nullcontext(None) if args.interface == 'direct' else
                 session(tools, calculate, schemas_for(tools), args.interface == 'mcp-flat'))
    results = {}
    failed = False
    # All sweep directories under this root share one managed inference port.
    verified = {}
    with (args.root / 'runs/mab2/.server-sweep.lock').open('a') as lock, transport as gateway:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.resume:
            if json.loads((parent / 'sweep.json').read_text()) != plan:
                raise ValueError('Resume requires the original tasks, model, interface and sweep plan')
        else:
            save(parent / 'sweep.json', plan)
        for cell in cells:
            label, variant = cell['id'], cell['prompt']
            path = parent / label
            model.max_tokens = cell['output']
            model.thinking = cell['thinking']
            model.history_field = 'reasoning'
            print(label, cell, flush=True)
            complete = args.resume and saved_episodes(path / 'episodes.jsonl', ids) == len(ids)
            if complete:
                # Recheck the manifest and rebuild summaries without reloading a completed server.
                saved = json.loads((path / 'manifest.json').read_text())
                model.served_context = cell['context']
                model.history_field = saved.get('history_field')
            else:
                model.served_context = ensure_context(args, model, cell['context'])
                key = (model.served_context, model.thinking)
                if args.budget and key in verified:
                    model.history_field = verified[key]
                else:
                    # Keep a short experimental cap from failing the compatibility
                    # check before it can be measured on the actual tasks.
                    check(model, tools, gateway[0] if gateway else None)
                    verified[key] = model.history_field
            status, path = run_arm(args, model, prompts[variant], source_hash, selected, tools,
                                   grade, http, arm=args.interface, transport=gateway, parent=parent,
                                   cell=label, prompt_version=variant, resume=bool(args.resume))
            failed |= bool(status)
            results[label] = read_results(path)
            comparisons = {name: dict(left=a, right=b, **paired(results[a], results[b], ids))
                           for name,(a,b) in contrasts.items() if b in results and a in results}
            save(parent / 'contrasts.json', comparisons)
            with (path / 'episodes.jsonl').open() as stream:
                measures = mab2_budget.metrics(json.loads(line) for line in stream)
            save(path / 'usage.json', measures)
            print(label, measures, flush=True)
            if args.budget and len(results[label]) != len(ids):
                raise RuntimeError('Model run interrupted. Inspect the local trace and resume this directory.')
    print(json.dumps(comparisons, indent=2))
    print('Inspect with bash scripts/gb10.sh mab2 review --open --run', parent)
    return int(failed)
