"""Offline summary of synthetic MedGemma trials. Answers stay in linked local files."""
from collections import Counter
from urllib.parse import quote

from scripts.study1_retrieval import CASES, QUESTION


def _case(chart):
    count, position = CASES[chart]
    return f'{count} {position}'


def _link(label, path):
    return f'[{label}]({quote(path)})'


def _counts(rows, key):
    counts = Counter(r[key] for r in rows)
    return ', '.join(f'{name} ×{n}' for name, n in sorted(counts.items())) or '—'


def _retrieval(lines, plan, live):
    lines.extend([
        '## Autonomous retrieval', '',
        'Evidence requires the observations through the first match and a separate source read, '
        'or the whole series for absence. Counts use the answer-producing request. '
        'Incomplete means evidence was missing from a completed consultation. '
        'Failed consultations are unscored. Pending cells have no result yet.', '',
        '| Model | Arm | Recorded / planned | Completed | Sufficient / completed | Incomplete | Unscored | Stops |',
        '|---|---|---:|---:|---:|---:|---:|---|',
    ])
    planned = Counter(job['arm'] for job in plan['live'])
    for size in plan['models']:
        for arm, total in planned.items():
            rows = [r for r in live if r['size'] == size and r['arm'] == arm]
            completed = [r for r in rows if r['status'] == 'completed']
            sufficient = sum(r['supported'] is True for r in completed)
            incomplete = sum(r['supported'] is False for r in completed)
            fraction = f'{sufficient}/{len(completed)}' if completed else '—'
            lines.append(f'| {size} | {arm} | {len(rows)}/{total} | {len(completed)} | {fraction} | '
                         f'{incomplete} | {len(rows)-len(completed)} | {_counts(rows, "stop")} |')
    lines.extend([
        '', 'Select a status to inspect the answer or the action count for the trace. '
        'The intervention column records what was sent. Direct answers can bypass the final notice.', '',
        '| Series | Model | Arm | Status | Evidence | Rows seen / required | Source opened | Intervention | Actions | Reads | Tokens in / out |',
        '|---|---|---|---|---|---:|---|---|---:|---:|---:|',
    ])
    for r in sorted(live, key=lambda r: (r['chart'], r['size'], r['arm'])):
        completed = r['supported'] is not None
        evidence = {True: 'sufficient', False: 'incomplete', None: 'unscored'}[r['supported']]
        seen = f"{r['covered']}/{r['required']}" if completed else '—'
        opened = {True: 'yes', False: 'no', None: '—'}[r['opened']] if completed else '—'
        sent = ', '.join(name for name in ('notice', 'ordered', 'extended') if r[name]) or '—'
        tokens = ' / '.join(str(r[k]) if r[k] is not None else '—' for k in ('input_tokens', 'output_tokens'))
        lines.append(f"| {_case(r['chart'])} | {r['size']} | {r['arm']} | {_link(r['status'], r['path'])} | "
                     f"{evidence} | {seen} | {opened} | {sent} | {_link(r['actions'], r['events'])} | "
                     f"{r['reads']} | {tokens} |")


def _fixed(lines, plan, fixed):
    lines.extend([
        '## Fixed evidence', '',
        'Each pair uses the same scripted retrieval history with tools disabled for synthesis. '
        'Open both responses to review the effect of changing the final instruction. '
        'Completed means a text answer was returned. Other outcomes are unscored.', '',
    ])
    for size in plan['models']:
        rows = [r for r in fixed if r['size'] == size]
        lines.append(f"- {size} · {len(rows)}/{len(plan['fixed'])} recorded · {_counts(rows, 'status')}")
    index = {(r['size'], r['contrast'], r['chart'], r['repeat'], r['arm']): r for r in fixed}
    for contrast, arms in enumerate((('baseline', 'coverage'), ('coverage', 'ordered'))):
        pairs = sorted({(job['chart'], job['repeat']) for job in plan['fixed'] if job['contrast'] == contrast})
        if not pairs:
            continue
        lines.extend(['', f'| Series | Model | Repeat | {arms[0]} | {arms[1]} |', '|---|---|---:|---|---|'])
        for chart, repeat in pairs:
            for size in plan['models']:
                cells = []
                for arm in arms:
                    row = index.get((size, contrast, chart, repeat, arm))
                    cells.append(_link(row['status'], row['path']) if row else 'pending')
                lines.append(f'| {_case(chart)} | {size} | {repeat+1} | {cells[0]} | {cells[1]} |')


def render(plan, live, fixed):
    lines = [f"# MedGemma retrieval · {plan['trial']}", '', f'> {QUESTION}', '',
             'Synthetic charts only. Answer correctness requires separate review. '
             'Series labels give the number of final observations and the position of the first match.', '']
    if 'max_new_tokens' in plan:
        lines.extend([f"Up to {plan['max_new_tokens']:,} new tokens per model call.", ''])
    for size, model in plan['models'].items():
        lines.append(f"- **{size}** · `{model['id']}` · revision `{model['revision']}`")
    if plan['live']:
        lines.append('')
        _retrieval(lines, plan, live)
    if plan['fixed']:
        lines.append('')
        _fixed(lines, plan, fixed)
    return '\n'.join(lines) + '\n'
