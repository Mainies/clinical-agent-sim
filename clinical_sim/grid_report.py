"""Recompute private source coverage from a grid's traces, including earlier grid runs."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean

from .context_grid import COHORT, metrics, reference_sets
from .snapshot import load_snapshot


def rows_for(folder):
    references = None
    identity = None
    for line in (folder / 'results.jsonl').read_text().splitlines():
        row = json.loads(line)
        if row['chart'] not in ('chart-126', 'chart-115'):
            raise ValueError('Unexpected chart')
        directory = folder / row['run']
        with (directory / 'trace.jsonl').open() as trace:
            workspace = json.loads(next(trace))
            start = json.loads(next(trace))
        profile = start['profile']
        arm = '/'.join(profile[key] for key in ('accounting', 'renderer', 'memory'))
        if (arm != row['arm'] or workspace['case_id'] != row['chart']
                or profile['limits']['context_max'] != row['limit'] or start['model']['model'] != row['model']):
            raise ValueError('Grid label differs from recorded configuration')
        current = (row['chart'], workspace['bundle_sha256'], row['model'], row['limit'], start['question'])
        if identity is None:
            identity = current
            chart, _ = load_snapshot(COHORT / row['chart'] / 'bundle.json',
                                     'http://127.0.0.1:8088/fhir', workspace['bundle_sha256'])
            references = reference_sets(chart)
        if current != identity:
            raise ValueError('Mixed snapshots, questions, models or budgets')
        yield {**row, **metrics(directory, references, row['model'] != 'scripted')}


def report(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['arm']].append(row)
    yield '| Accounting / view / memory | Completed | Targets seen | In last request | All targets cited | Triage cited | All administrations seen | Masked runs | Mean input tokens per run |'
    yield '|---|---:|---:|---:|---:|---:|---:|---:|---:|'
    for arm, group in sorted(groups.items()):
        ok = [r for r in group if r['status'] == 'completed']
        live = bool(ok) and ok[0]['model'] != 'scripted'

        def count(test):
            return f'{sum(bool(test(r)) for r in ok)}/{len(ok)}' if ok else '—'

        def fraction(field):
            n = sum(r['targets'] for r in ok)
            return f'{sum(r[field] for r in ok)}/{n}' if n else '—'

        measured = ok and all(r['total'] is not None for r in ok)
        cells = [arm, f'{len(ok)}/{len(group)}', fraction('delivered'), fraction('last'),
                 count(lambda r: r['targets'] and r['cited'] == r['targets']) if live else '—',
                 count(lambda r: r['triage_cited']) if live and ok[0]['triage_total'] else '—',
                 count(lambda r: r['administrations'] and r['administrations_seen'] == r['administrations']),
                 count(lambda r: r['issues'].get('masked')),
                 f"{mean(r['total'] for r in ok):,.0f}" if measured else '—']
        yield '| ' + ' | '.join(cells) + ' |'
    yield ''
    yield 'Coverage uses completed runs. Targets are source rows explicitly marked “Not Given” (including qualifiers). Counts measure record exposure and citation overlap. Check the actual claims separately. Input includes repeated context across calls.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('grid', type=Path)
    args = parser.parse_args()
    print('\n'.join(report(rows_for(args.grid))))


if __name__ == '__main__':
    main()
