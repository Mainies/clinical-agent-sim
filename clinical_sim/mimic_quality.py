"""Private extraction accounting. Never attach this report to a visible chart."""
from collections import Counter
import json

from .mimic import EXT
from .mimic_extract import STRICT, CONTEXT

VERSION = 'mimic-quality/1'


def by_admission(db):
    """Read compact counts before the streaming case cursor takes over."""
    result = {}
    for admission, stream, bucket, n in db.execute(
        'SELECT hadm_id,stream,bucket,sum(n) FROM clock_counts GROUP BY ALL'
    ).fetchall():
        result.setdefault(str(admission), {}).setdefault(stream, {})[bucket] = int(n)
    return result


def reconcile(packet, bundle, ledger):
    """Every selected row, including duplicate values, must be traceable exactly once."""
    expected = {'/strict_24h_evidence/case': packet['strict_24h_evidence']['case']}
    for domain, sections in [('strict_24h_evidence', STRICT), ('supplementary_context', CONTEXT)]:
        for section in sections:
            for i, row in enumerate(packet[domain][section]):
                expected[f'/{domain}/{section}/{i}'] = row
    links = {item['resource']: item['pointer'] for item in ledger}
    if len(links) != len(ledger) or Counter(links.values()) != Counter(expected.keys()):
        raise ValueError('Incomplete or duplicated projection ledger')
    encounters = 0
    for entry in bundle['entry']:
        resource = entry['resource']
        if resource['resourceType'] == 'Encounter':
            encounters += 1
            continue
        pointer = links.pop(resource['resourceType'] + '/' + resource['id'], None)
        extensions = resource.get('extension', [])
        pointers = [e['valueString'] for e in extensions if e['url'] == EXT + 'source-pointer']
        rows = [json.loads(e['valueString']) for e in extensions if e['url'] == EXT + 'source-row']
        if pointer is None or pointers != [pointer] or rows != [expected[pointer]]:
            raise ValueError('Published resource disagrees with source projection')
    if links or encounters != 1:
        raise ValueError('Incomplete published chart')


def report(packet, bundle, ledger, modules, counts):
    reconcile(packet, bundle, ledger)
    strict, context = packet['strict_24h_evidence'], packet['supplementary_context']
    streams = {k: ('icu' if k == 'icu_vitals' else 'hosp', strict[k]) for k in STRICT}
    streams['edstays'] = ('ed', [])
    extra = 'ed_phase_labs_available_by_cutoff'
    streams.update({k: ('ed', context[k]) for k in CONTEXT if k != extra})
    if counts.keys() - streams.keys() or (context[extra] and 'ed' not in modules):
        raise ValueError('Unexpected extraction stream')
    result = {}
    for name, (module, rows) in streams.items():
        buckets = counts.get(name, {})
        published = len(rows)
        selected = buckets.get(name, 0)
        if name == 'labs':
            published += len(context[extra])
            if len(context[extra]) != buckets.get(extra, 0):
                raise ValueError('ED lab count mismatch')
            selected += len(context[extra])
        if published != selected:
            raise ValueError(f'Publication count mismatch for {name}')
        if module not in modules:
            if buckets or published:
                raise ValueError('Rows from an unloaded module')
            result[name] = dict(status='module_not_loaded')
            continue
        if name == 'edstays':
            result[name] = dict(status='linkage', buckets=buckets)
            continue
        combined = rows + context[extra] if name == 'labs' else rows
        fields = sorted({field for row in combined for field in row})
        missing = {field: sum(row.get(field) is None or
                              isinstance(row[field], str) and not row[field].strip()
                              for row in combined) for field in fields}
        status = 'published' if published else ('excluded' if buckets else 'no_linked_rows')
        result[name] = dict(status=status, considered=sum(buckets.values()), published=published,
                            buckets=buckets, missing_among_published=missing)
    return dict(version=VERSION, streams=result)
