"""Replay multi-row view pages against loopback HAPI, comparing GETs with read-only batches.

Research probe only. No policy calls, server writes, clinical output or changes to saved runs.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median
import sys
from time import perf_counter
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from clinical_sim.fhir_access import NoRedirect
from clinical_sim.view_access import membership, page_result, parameters
from clinical_sim.view_eval import candidates, read, release_source, sha


def batch_payload(refs):
    if not 2 <= len(refs) <= 10 or len(set(refs)) != len(refs) or any(
        not re.fullmatch(r'[A-Z][A-Za-z]+/[A-Za-z0-9.-]{1,64}', ref) or ref.split('/')[1] in ('.', '..')
        for ref in refs
    ):
        raise ValueError('Expected distinct relative resource IDs from one page')
    return dict(resourceType='Bundle', type='batch',
                entry=[dict(request=dict(method='GET', url=ref)) for ref in refs])


def unpack(body, refs):
    entries = body.get('entry', [])
    if (body.get('resourceType') != 'Bundle' or body.get('type') != 'batch-response'
            or len(entries) != len(refs)):
        raise ValueError('Incomplete or invalid batch envelope')
    records = []
    for ref, entry in zip(refs, entries, strict=True):
        record = entry.get('resource', {})
        if (entry.get('response', {}).get('status', '').partition(' ')[0] != '200'
                or record.get('resourceType', '') + '/' + record.get('id', '') != ref):
            raise ValueError('Failed, missing or misplaced entry')
        records.append(record)
    return records


def batch_read(access, refs):
    # The release loader fixes the loopback server. No trace-supplied URL is executed.
    if any(ref not in access.expected for ref in refs):
        raise ValueError('Outside the pinned snapshot')
    request = Request(access.base, data=json.dumps(batch_payload(refs)).encode(),
                      headers={'Content-Type': 'application/fhir+json', 'Accept': 'application/fhir+json'})
    with build_opener(ProxyHandler({}), NoRedirect).open(request, timeout=20) as response:
        if response.status != 200:
            raise ValueError('Unexpected batch status')
        body = response.read(4_000_001)
    if len(body) > 4_000_000:
        raise ValueError('Probe response size limit exceeded')
    records = unpack(json.loads(body), refs)
    for record in records:
        access._validate_resource(record)
    return records


def serial_read(access, refs):
    return [access.execute('fhir_read', dict(resource_type=kind, id=identity))['fhir']
            for kind, identity in (ref.split('/') for ref in refs)]


def pages(folder, runs):
    manifest, questions = candidates(folder)
    if read(runs / 'plan.json')['manifest_sha256'] != sha(folder / 'manifest.json'):
        raise ValueError('Different evaluation release')
    for row in map(json.loads, (runs / 'runs.jsonl').read_text().splitlines()):
        if row['arm'] != 'shared':
            continue
        directory = (runs / row['run']).resolve()
        if directory.parent != runs.resolve():
            raise ValueError('Invalid run directory')
        chart = questions[row['item']]['chart']
        access, _ = release_source(folder, manifest, chart)
        index = membership(list(access.expected.values()))
        with (directory / 'trace.jsonl').open() as stream:
            for event in map(json.loads, stream):
                if (event['kind'] != 'tool_result' or event['name'] != 'clinical_view'
                        or event['outcome'] != 'success' or event.get('recalled_from') is not None):
                    continue
                name, offset, limit = parameters(event['arguments'])
                refs = index[name][offset:offset + limit]
                if len(refs) != len(event['http']):
                    raise ValueError('Recorded read count differs from the pinned page')
                if len(refs) > 1:
                    yield access, refs, name, offset, len(index[name]), event['result']


def probe(folder, runs, repeats):
    if repeats < 1:
        raise ValueError('At least one paired repeat is required')
    times = defaultdict(list)
    count = reads = 0
    for access, refs, name, offset, total, recorded in pages(folder, runs):
        methods = [('serial', serial_read), ('batch', batch_read)]
        for iteration in range(repeats):
            results = {}
            for label, fetch in (methods if (count + iteration) % 2 == 0 else methods[::-1]):
                start = perf_counter()
                records = fetch(access, refs)
                page = page_result(name, offset, total, records)
                elapsed = perf_counter() - start
                if page != recorded:
                    raise ValueError('Projection or source receipts differ from the original trace')
                results[label] = records
                times[label].append(elapsed)
            if results['serial'] != results['batch']:
                raise ValueError('Source content or version differs between transports')
        count += 1
        reads += len(refs)
    if not count:
        raise ValueError('No multi-row pages found')
    return dict(pages=count, reads_per_pass=reads, paired_repeats=repeats,
                transport={k: dict(median_page_ms=round(median(v)*1000, 2),
                                   mean_pass_ms=round(sum(v)*1000/repeats, 2)) for k, v in times.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, default=ROOT / 'runs/view-evals/release-2')
    parser.add_argument('--runs', type=Path, default=ROOT / 'runs/view-pairs/luna-2')
    parser.add_argument('--repeats', type=int, default=4)
    args = parser.parse_args()
    print(json.dumps(probe(args.release, args.runs, args.repeats), indent=2))
