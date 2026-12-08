"""Build a private, offline review copy from recorded view evaluations. No inference."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .provenance import contains_opening
from .view_eval import candidates, read, sha

STATIC = Path(__file__).parent / 'static'


def pinned(path, digest):
    if sha(path) != digest:
        raise ValueError(f'Changed input: {path.name}')
    return read(path)


def trace(folder, report, item, snapshot, release, annotation=None):
    path = folder / report['run'] / 'trace.jsonl'
    digest = sha(path)
    events = [json.loads(line) for line in path.read_text().splitlines()]
    start, = (e for e in events if e['kind'] == 'started')
    result = events[-1]['result']
    if (report['manifest_sha256'] != release or report['item'] != item['id']
            or result['run_id'] != report['run'] or result['status'] != report['status']
            or start['question'] != item['question'] or start['snapshot_sha256'] != snapshot['snapshot_sha256']
            or start['scope'] != snapshot['scope']):
        raise ValueError('Review does not match the recorded question, run or snapshot')
    manual = report.get('manual_review', {})
    if manual and manual['trace_sha256'] != digest:
        raise ValueError('Changed reviewed trace')
    if annotation and (annotation['trace_sha256'] != digest or annotation['item'] != item['id']):
        raise ValueError('Threshold annotation belongs to another trace')
    steps, opening, last = {}, [], []
    openings, seen, represented = set(), set(), {}
    for e in events:
        kind = e['kind']
        if kind == 'model_request' and contains_opening(e['payload'], start['opening_sha256']):
            openings.add(e['call'])
        if kind == 'model_request' and not opening:
            p = e['payload']
            opening = [m.get('content') for m in p.get('messages', p.get('input', []))
                       if m.get('role') in ('system', 'developer', 'user')]
        elif kind == 'model_response':
            last = e['observation_actions']
            if e['call'] in openings:
                seen.update(r['reference'] for r in start['initial_records'])
            for action in last:
                seen.update(represented[action])
        elif kind == 'tool_attempt':
            steps[e['action']] = dict(number=e['action'], name=e['name'], args=e['raw_arguments'])
        elif kind == 'tool_result':
            steps[e['action']].update(outcome=e['outcome'], http=len(e.get('http') or []))
        elif kind == 'observation':
            represented[e['action']] = ([] if e['withheld'] else
                                         [r['reference'] for r in e.get('represented') or []])
            steps[e['action']].update(withheld=e['withheld'], text=(e.get('observation') or {}).get('content'),
                                      represented=len(e.get('represented') or []))
    targets = set(item['reference'].get('anchors', []))
    for number, step in steps.items():
        step['targets'] = sorted(targets.intersection(represented.get(number, [])))
    inventory = set(item['reference']['inventory']) & seen
    evidence = report.get('evidence')
    if evidence and len(inventory) != evidence['inventory_represented']:
        raise ValueError('Recorded inventory coverage differs from trace')
    return dict(seen=sorted(inventory), model=start['model']['model'], run=report['run'], digest=digest, opening=opening,
                status=result['status'], stop=result['stop_reason'], answer=result.get('answer'),
                steps=list(steps.values()), last=last, evidence=report.get('evidence'),
                navigation=report.get('navigation_verified'), annotation=annotation)


def suite(folder, runs):
    manifest, items = candidates(folder)
    release = sha(folder / 'manifest.json')
    refs = pinned(folder / 'private/references.json', manifest['references_sha256'])
    rows = []
    def item(key):
        q = items[key]
        snap = manifest['snapshots'][q['chart']]
        row = dict(**q, reference=refs[key], bundle=snap['bundle_sha256'], arms={})
        rows.append(row)
        return row, snap

    if (runs / 'pairs.json').exists():
        if read(runs / 'plan.json')['manifest_sha256'] != release:
            raise ValueError('Paired plan belongs to a different release')
        notes = runs / 'threshold-review.json'
        annotations = {r['run']: r for r in read(notes)['rows']} if notes.exists() else {}
        for pair in read(runs / 'pairs.json'):
            row, snap = item(pair['item'])
            row.update(repeat=pair['repeat'], comparable=pair['comparable'])
            for name, cell in pair['arms'].items():
                if not cell:
                    continue
                report = read(runs / cell['run'] / 'review.json')
                if report['run'] != cell['run']:
                    raise ValueError('Paired run mismatch')
                arm = trace(runs, report, row, snap, release, annotations.get(cell['run']))
                arm['metrics'] = {k: cell[k] for k in ('http','input_tokens','output_tokens','tool_errors','view_attempts')}
                row['arms'][name] = arm
        return dict(kind='paired', release=release, rows=rows)

    root = folder.parent
    metadata = read(root / 'manifest.private.json')
    quality = {c['chart']: c['quality_sha256'] for c in metadata['cases']}
    validation = read(root / 'import-check/report.json')
    checks = {r['case_id']: r for r in validation['cases']}
    for report in read(runs / 'review.json'):
        row, snap = item(report['item'])
        chart = row['chart']
        check = checks[chart]
        if check['bundle_sha256'] != row['bundle']:
            raise ValueError('Import report belongs to a different bundle')
        row['quality'] = pinned(root / chart / 'private/quality.json', quality[chart])['streams']
        row['importCheck'] = check
        row['arms']['script'] = trace(runs, report, row, snap, release)
    if Counter(r['id'] for r in rows) != Counter(items.keys()):
        raise ValueError('Navigation report does not cover the release exactly once')
    return dict(kind='navigation', release=release, rows=rows,
                validation={k:v for k,v in validation.items() if k!='cases'})


def html(suites):
    data = json.dumps(suites, ensure_ascii=True, separators=(',', ':')).replace('<', r'\u003c')
    template = (STATIC / 'benchmark_reader.html').read_text()
    return (template.replace('/*LICENSE*/', '/*'+(STATIC / 'markdown-it.LICENSE').read_text()+'*/')
            .replace('/*MARKDOWN*/', (STATIC / 'markdown-it.min.js').read_text())
            .replace('/*READER*/', (STATIC / 'benchmark_reader.js').read_text())
            .replace('/*DATA*/', data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', nargs=2, action='append', required=True, type=Path,
                        metavar=('EVALUATION', 'RUNS'))
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    suites = [suite(*pair) for pair in args.suite]
    document = html(suites)
    args.out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.out.touch(mode=0o600, exist_ok=False)
    args.out.write_text(document, encoding='utf-8')
    print(f'Private review copy with {sum(len(s["rows"]) for s in suites)} question rows')


if __name__ == '__main__':
    main()
