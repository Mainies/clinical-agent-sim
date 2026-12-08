"""Project saved MedAgentBench episodes into an offline reviewer. Never dispatch calls."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import webbrowser

from .mab2_trace import ARMS, arguments, saved_paths
from .mab2_budget import BUDGETS, metrics
from .offline_reader import html
from .mab2_patient_audit import annotate


def turns(row, schemas):
    messages = row['messages']
    usage = row.get('usage', [])
    seen = {}
    result = []
    for i, message in enumerate(messages):
        if message['role'] != 'assistant':
            continue
        number = len(result) + 1
        calls = message.get('tool_calls') or []
        following = messages[i+1] if i+1 < len(messages) else {}
        turn = dict(number=number, calls=[], usage=usage[number-1] if number <= len(usage) else {})
        for j, call in enumerate(calls, 1):
            name, body, issues, key = arguments(call, schemas)
            match = (len(calls) == 1 and following.get('role') == 'tool'
                     and call.get('id') is not None and following.get('tool_call_id') == call['id'])
            turn['calls'].append(dict(name=name, arguments=body, issues=issues, repeat=seen.get(key),
                                      returned=match, output=following.get('content') if match else None))
            if key is not None:
                seen.setdefault(key, f'{number}.{j}')
        result.append(turn)
    return result


def outcome(row, history):
    if row['score'] is None:
        return 'Unscored'
    if row['status'] == 'graded':
        return 'Grader accepted' if row['score'] else 'Grader rejected'
    if row['status'] == 'missing_or_multiple_calls' and history:
        return 'Batch rejected' if history[-1]['calls'] else 'No structured call'
    return {'invalid_call': 'Invalid arguments', 'step_limit': 'Step limit'}.get(row['status'], row['status'])


def collect(paths):
    rows, manifests, warnings = {}, {}, []
    for path in paths:
        log = path / 'episodes.jsonl'
        if not log.exists():
            continue
        raw = (path / 'manifest.json').read_bytes()
        manifest = json.loads(raw)
        interface = manifest.get('arm', 'direct')
        arm = manifest.get('cell') or interface
        if interface not in ARMS or arm not in (*ARMS, 'baseline','a','b','c','d', *(c[0] for c in BUDGETS)) or arm in manifests:
            raise ValueError('Unexpected or duplicate benchmark arm')
        schemas = {t['function']['name']: t['function']['parameters'] for t in manifest['tools']}
        manifests[arm] = dict(interface=interface, thinking=manifest.get('thinking'),
                              history_field=manifest.get('history_field'), context=manifest.get('context_limit'),
                              output=manifest.get('max_tokens'), prompt=manifest.get('prompt_version'),
                              prompt_hash=manifest.get('prompt_sha256'), model=manifest.get('model'), suite=manifest.get('suite'),
                              steps=manifest.get('steps'), upstream=manifest.get('upstream'),
                              digest=sha256(raw).hexdigest(), schemas=schemas)
        expected = set(manifest.get('tasks', []))
        found = set()
        usage = []
        with log.open('rb') as stream:
            for line in stream:
                if not line.endswith(b'\n'):
                    warnings.append(f'{arm} has an unfinished final line. Regenerate after completion.')
                    break
                episode = json.loads(line)
                usage.append(dict(usage=episode.get("usage", [])))
                identity = episode['id']
                if identity in found or (expected and identity not in expected):
                    raise ValueError('Duplicate or unexpected task in run')
                found.add(identity)
                messages = episode['messages']
                question, = [m['content'] for m in messages if m['role'] == 'user']
                row = rows.setdefault(identity, dict(id=identity, chart=identity, question=question, arms={}))
                if row['question'] != question:
                    raise ValueError('Cannot compare different prompts under the same task ID')
                history = turns(episode, schemas)
                row['arms'][arm] = dict(
                    patientFlags=annotate(history), digest=sha256(line).hexdigest(), score=episode['score'], status=episode['status'],
                    outcome=outcome(episode, history), stage=episode.get('stage'), error=episode.get('error'),
                    system=[m['content'] for m in messages if m['role']=='system'], turns=history,
                    answer=[t['value'] for t in episode.get('trace', []) if t.get('type')=='finish'],
                    reads=sum(e.get('stage')=='tool' for e in episode.get('http', [])))
        manifests[arm]['usage'] = metrics(usage)
        if expected - found:
            warnings.append(f'{arm} has {len(expected-found)} planned tasks without saved results.')
    if not rows:
        raise SystemExit('No completed episodes in this run.')
    # Preserve worksheet keys for historical reports when adding display metrics.
    fields = ('interface','context','output','prompt','prompt_hash','model','suite',
              'steps','upstream','digest','schemas')
    identity = {k:{f:v[f] for f in fields} for k,v in manifests.items()}
    release = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return dict(release=release, manifests=manifests, warnings=warnings, rows=list(rows.values()))


def build(args):
    directory, paths = saved_paths(args)
    data = collect(paths)
    if (directory / 'sweep.json').exists():
        plan = json.loads((directory / 'sweep.json').read_text())
        contrasts = directory / 'contrasts.json'
        if contrasts.exists():
            data['contrasts'] = json.loads(contrasts.read_text())
        for cell in plan['cells']:
            if cell['id'] not in data['manifests']:
                data['warnings'].append('No recorded episodes for ' + cell['id'])
    document = html([data], 'mab2_reader.js')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory,
                                     prefix='review-', suffix='.private.html', delete=False) as output:
        output.write(document)
    url = Path(output.name).resolve().as_uri()
    print(f"Private review of {len(data['rows'])} tasks. Keep on the authorised machine.\n{url}")
    if args.open and not webbrowser.open(url):
        print('Open the printed file address in a browser on this machine.')
