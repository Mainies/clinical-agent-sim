"""Matched prompt and token-budget development sweep on one fixed interface."""
from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from .mab2 import adapt_prompt, calculate, check, run_arm, schemas_for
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


def sweep(args, model, prompt, selected, tools, grade, http):
    ids = [t['id'] for t in selected]
    source_hash = sha256(prompt.encode()).hexdigest()
    prompts = {'original': adapt_prompt(prompt), 'serial-v1': SERIAL}
    parent = args.root / 'runs/mab2' / (datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ-') + uuid4().hex[:8])
    parent.mkdir(parents=True, mode=0o700)
    print('Sweep directory', parent, flush=True)
    plan = dict(version=1, interface=args.interface, suite=args.suite, model=args.model,
                tasks=ids, cells=[dict(id=k, context=c, output=n, prompt=p) for k,c,n,p in CELLS])
    (parent / 'sweep.json').write_text(json.dumps(plan, indent=2))
    transport = (nullcontext(None) if args.interface == 'direct' else
                 session(tools, calculate, schemas_for(tools), args.interface == 'mcp-flat'))
    results = {}
    failed = False
    with transport as gateway:
        for label, context, tokens, variant in CELLS:
            model.max_tokens = tokens
            model.served_context = ensure_context(args, model, context)
            check(model, tools)
            print(f'{label}: {args.interface} / {context} context / {tokens} output / {variant}', flush=True)
            status, path = run_arm(args, model, prompts[variant], source_hash, selected, tools,
                                   grade, http, arm=args.interface, transport=gateway, parent=parent,
                                   cell=label, prompt_version=variant)
            failed |= bool(status)
            results[label] = read_results(path)
            comparisons = {name: dict(left=a, right=b, **paired(results[a], results[b], ids))
                           for name,(a,b) in CONTRASTS.items() if b in results and a in results}
            (parent / 'contrasts.json').write_text(json.dumps(comparisons, indent=2))
    print(json.dumps(comparisons, indent=2))
    print('Inspect with bash scripts/gb10.sh mab2 review --open --run', parent)
    return int(failed)
