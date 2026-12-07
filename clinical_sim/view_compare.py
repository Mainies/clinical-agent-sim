"""Paired, standalone consultations on pinned demo charts served by local HAPI."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
from urllib.parse import urlsplit

from .agent import ModelConfig, RunLog
from .evidence import fingerprint
from .graph_runner import ConsultationEngine
from .harness import Profile
from .view_results import markdown, summarise
from .view_eval import ROOT, candidates, read, release_source, review_item, sha, write


def profiles():
    baseline = Profile.load(ROOT / 'config/context-pilot.json')
    shared = Profile.load(ROOT / 'config/shared-views.json')
    if shared != replace(baseline, tools=(*baseline.tools, 'clinical_view')):
        raise ValueError('Profiles must differ only by adding clinical_view')
    return {'baseline': baseline, 'shared': shared}


def schedule(ids, repeats):
    """Alternate the first interface by item and reverse it on successive repeats."""
    for repeat in range(repeats):
        for position, identity in enumerate(ids):
            arms = ['baseline', 'shared']
            if (position + repeat) % 2:
                arms.reverse()
            for arm in arms:
                yield dict(item=identity, repeat=repeat + 1, arm=arm)


def usage_total(events, standard, alternate):
    responses = [e.get('usage') or {} for e in events if e['kind'] == 'model_response']
    if any(e['kind'] == 'model_failure' for e in events):
        return None
    counts = [u.get(standard, u.get(alternate)) for u in responses]
    if counts and all(type(n) is int and n >= 0 for n in counts):
        return sum(counts)
    return None


def measure(folder, cell, directory, plan):
    review = review_item(folder, cell['item'], directory)
    events = [json.loads(line) for line in (directory / 'trace.jsonl').read_text().splitlines()]
    start = next(e for e in events if e['kind'] == 'started')
    if (start['profile'] != plan['profiles'][cell['arm']] or start['model'] != plan['model']
            or review['run'] != directory.name):
        raise ValueError('Trace differs from planned model, profile or run')
    # Leave any reviewer annotations in place when rebuilding paired metrics.
    if not (directory / 'review.json').exists():
        write(directory / 'review.json', review)
    result = events[-1]['result']
    initial = {r['reference'] for r in start['initial_records']}
    common = dict(start['capabilities'])
    if cell['arm'] == 'shared':
        common.pop('clinical_view')
    contract = fingerprint(dict(tools=common, policy=start['policy_version'], renderer=start['renderer_version'],
                           runtime=start['runtime_versions'], prompt=start['prompt_version']))
    row = dict(**cell, run=directory.name, status=result['status'], stop=result['stop_reason'],
               common_contract_sha256=contract, search_version=common['fhir_search']['version'],
               opening_sha256=start['opening_sha256'], actions=result['actions'], calls=result['model_calls'],
               http=sum(len(e.get('http', [])) for e in events if e['kind'] in ('tool_result', 'tool_failure')),
               view_attempts=sum(e['kind'] == 'tool_attempt' and e['operation'] == 'clinical_view' for e in events),
               tool_errors=sum(e['kind'] == 'tool_result' and e['outcome'] != 'success' for e in events),
               recalls=sum(e['kind'] == 'tool_result' and e.get('recalled_from') is not None for e in events),
               input_tokens=usage_total(events, 'input_tokens', 'prompt_tokens'),
               output_tokens=usage_total(events, 'output_tokens', 'completion_tokens'),
               seconds=result['elapsed_seconds'], evidence=None)
    if (ev := review['evidence']) is not None:
        ref = review['manual_review']['reference']
        row['evidence'] = dict(anchors=ev['anchor_count'], initial=len(initial.intersection(ref['anchors'])),
                               distinct_text=ev.get('distinct_text'),
                               empty_view_delivered=ev['empty_view_delivered'],
                               empty_search_actions=ev.get('empty_search_actions', []),
                               exposed=len(ev['represented']), final=len(ev['in_answer_request']),
                               cited=len(ev['cited']), inventory=ev['inventory_count'],
                               seen=ev['inventory_represented'], bodies=len(ev['inline_text_in_answer_request']))
    return row


def compare(folder, out, config, selection=(), repeats=1):
    manifest, items = candidates(folder)
    ids = list(selection or items)
    if manifest['suite'] not in ('demo', 'expanded'):
        raise ValueError('Paired searches require the HAPI-backed demo. Synthetic fixtures support scripted reads only.')
    if repeats < 1 or len(set(ids)) != len(ids) or not set(ids) <= items.keys():
        raise ValueError('Choose distinct release items and a positive repeat count')
    config.validate()
    arms = profiles()
    cells = list(schedule(ids, repeats))
    release = sha(folder / 'manifest.json')
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    write(out / 'plan.json', dict(manifest_sha256=release, model=config.public(), cells=cells,
                                  profiles={k: asdict(v) for k, v in arms.items()}))
    for cell in cells:
        item = items[cell['item']]
        chart = item['chart']
        access, digest = release_source(folder, manifest, chart)
        log = RunLog(out)
        log.emit('workspace_context', bundle_sha256=digest, case_id=chart, clinical_score=None)
        record = dict(**cell, run=log.directory.name)
        with (out / 'runs.jsonl').open('a') as stream:
            print(json.dumps(record), file=stream)
        result = ConsultationEngine(arms[cell['arm']]).run(access, config, item['question'], log)
        print(cell['item'], cell['arm'], result['status'], flush=True)
        if result['status'] == 'infrastructure_failure' and result['model_calls'] <= 1:
            break

    return report(folder, out)


def report(folder, out):
    """Rebuild paired metrics from finished traces without sending model requests."""
    plan = read(out / 'plan.json')
    cells = plan['cells']
    if sha(folder / 'manifest.json') != plan['manifest_sha256']:
        raise ValueError('Release changed during comparison')
    rows = []
    used = set()
    for line in (out / 'runs.jsonl').read_text().splitlines():
        cell = json.loads(line)
        directory = (out / cell.pop('run')).resolve()
        if (directory.parent != out.resolve() or directory in used or len(rows) >= len(cells)
                or cell != cells[len(rows)]):
            raise ValueError('Unexpected run path or cell')
        used.add(directory)
        rows.append(measure(folder, cell, directory, plan))
    pairs = pair_results(cells, rows)
    _, questions = candidates(folder)
    references = read(folder / 'private/references.json')
    strata = summarise(pairs, questions, references)
    write(out / 'strata.json', strata)
    (out / 'strata.md').write_text(markdown(strata), encoding='utf-8')
    write(out / 'pairs.json', pairs)
    (out / 'summary.md').write_text(summary(pairs, plan), encoding='utf-8')
    return pairs


def summary(pairs, plan):
    lines = ['# Paired chart consultations', '', f"Model `{plan['model']['model']}`",
             '', f"Release manifest `{plan['manifest_sha256']}`", '',
             'Counts describe evidence exposure. Clinical correctness requires review. '
             'A dash means unavailable. A zero denominator means the snapshot has no matching targets.',
             '', '| Item | Repeat | Interface | Status | View attempts | Actions | Errors | HTTP | Input tokens | '
             'Inventory seen | Targets in final request | Targets cited | Records with text in final request | Distinct target texts in final request |',
             '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for pair in pairs:
        for arm in ('baseline', 'shared'):
            row = pair['arms'].get(arm, {})
            evidence = row.get('evidence')
            counts = ['-'] * 5
            if evidence:
                distinct = evidence.get('distinct_text')
                counts = [f"{evidence['seen']}/{evidence['inventory']}",
                          f"{evidence['final']}/{evidence['anchors']}",
                          f"{evidence['cited']}/{evidence['anchors']}", evidence['bodies'],
                          f"{distinct['in_answer_request']}/{distinct['targets']}" if distinct else '-']
            status = f"[{row['status']}]({row['run']}/review.json)" if row else 'unrun'
            values = [pair['item'], pair['repeat'], arm, status,
                      *(row.get(k) for k in ('view_attempts', 'actions', 'tool_errors', 'http', 'input_tokens')), *counts]
            lines.append('| ' + ' | '.join('-' if v is None else str(v) for v in values) + ' |')
    complete = sum(p['comparable'] for p in pairs)
    lines.extend(['', f'{complete}/{len(pairs)} pairs completed with matching opening packets and common tool contracts.',
                  '', 'Open a status link for private review. The answer is in result.json alongside it. '
                  'Document body counts require decoded inline text. A directory citation alone cannot verify a finding.',
                  '', 'For empty inventories check empty_view_delivered and empty_search_actions in pairs.json. '
                  'Inspect the filters in each search before interpreting zero matches. Errors count rejected or '
                  'unsuccessful tool results. Check run status separately for infrastructure failures.', ''])
    return '\n'.join(lines)


def pair_results(cells, rows):
    """Preserve planned denominators when a service failure cuts a batch short."""
    if len(rows) > len(cells) or any(
        any(row[key] != value for key, value in cell.items())
        for row, cell in zip(rows, cells)
    ):
        raise ValueError('Run order differs from the comparison plan')
    pairs = []
    for i in range(0, len(cells), 2):
        pair = rows[i:i+2]
        comparable = (len(pair) == 2 and all(r['status'] == 'completed' for r in pair)
                      and pair[0]['opening_sha256'] == pair[1]['opening_sha256']
                      and pair[0]['common_contract_sha256'] == pair[1]['common_contract_sha256'])
        pairs.append(dict(item=cells[i]['item'], repeat=cells[i]['repeat'], comparable=comparable,
                          arms={r['arm']: r for r in pair}))
    return pairs


def luna_config(path):
    """Bind the viewer's local key to the OpenAI endpoint regardless of shell overrides."""
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip().startswith('OPENAI_API_KEY='):
            key = line.split('=', 1)[1].strip().strip('"\'')
            if key:
                return ModelConfig(model='gpt-6-luna', api_key=key)
    raise ValueError('Missing OPENAI_API_KEY in the selected file')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--item', action='append', default=[])
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--hosted', action='store_true', help='Allow the configured external model endpoint')
    parser.add_argument('--luna-env', type=Path, help='Use OpenAI Luna with the viewer key file (requires --hosted)')
    parser.add_argument('--report-only', action='store_true', help='Recheck existing traces offline')
    args = parser.parse_args()
    if args.report_only:
        return int(not all(p['comparable'] for p in report(args.folder, args.out)))
    if args.luna_env and not args.hosted:
        parser.error('--luna-env requires --hosted because selected chart evidence goes to OpenAI')
    cfg = luna_config(args.luna_env) if args.luna_env else ModelConfig.from_env()
    if urlsplit(cfg.base_url).hostname not in ('localhost', '127.0.0.1', '::1') and not args.hosted:
        parser.error('Set a local CLINICAL_MODEL_BASE_URL or explicitly allow hosted chart transmission with --hosted')
    pairs = compare(args.folder, args.out, cfg, args.item, args.repeats)
    count = sum(p['comparable'] for p in pairs)
    print(f'{count}/{len(pairs)} comparable pairs in {args.out}. Clinical grading remains manual.')
    return int(count != len(pairs))


if __name__ == '__main__':
    raise SystemExit(main())
