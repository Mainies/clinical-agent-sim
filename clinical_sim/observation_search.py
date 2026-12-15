"""Exact coded Observation search over one authorised, immutable patient snapshot.

The private index determines membership and order. Only separately verified reads
provide displayed results. A page counts parent records, even if several components
or equivalent codings match. No clinical interpretation or unit conversion occurs.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
import re

from jsonschema import Draft202012Validator

from .clinical_views import _concept, _finding, _reference, _row, _times
from .evidence import fingerprint, resources
from .fhir_access import InfrastructureError, ToolInputError
from .provenance import record_ids


NAME = 'observation_search'
VERSION = '1'
_INSTANT = (r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9]'
            r'(?:\.[0-9]{1,6})?(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))$')
_STATUSES = ['registered', 'preliminary', 'final', 'amended', 'corrected',
             'cancelled', 'entered-in-error', 'unknown']
PARAMETERS = {
    'type': 'object', 'required': ['code'], 'additionalProperties': False,
    'properties': {
        # Unlike $, the negative lookahead also rejects a final newline.
        'code': {'type': 'string', 'pattern': r'^\S+(?: \S+)*(?![\s\S])', 'maxLength': 256},
        'system': {'type': 'string', 'pattern': r'^\S+(?![\s\S])', 'maxLength': 512},
        'status': {'type': 'string', 'enum': _STATUSES},
        'start': {'type': 'string', 'pattern': _INSTANT},
        'end': {'type': 'string', 'pattern': _INSTANT},
        'start_inclusive': {'type': 'boolean', 'default': True},
        'end_inclusive': {'type': 'boolean', 'default': False},
        'order': {'type': 'string', 'enum': ['asc', 'desc'], 'default': 'desc'},
        'offset': {'type': 'integer', 'minimum': 0, 'default': 0},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10, 'default': 10},
    },
}
_VALIDATOR = Draft202012Validator(PARAMETERS)


def _instant(value):
    """Use one fixed UTC representation. Never manufacture midnight or truncate fractions."""
    if isinstance(value, str) and re.fullmatch(_INSTANT, value):
        try:
            return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec='microseconds')
        except (OverflowError, ValueError):
            pass
    return None


def _parts(record):
    yield 'Observation', record
    for i, part in enumerate(record.get('component', [])):
        yield f'Observation.component[{i}]', part


def _entry(record):
    # Server-assigned metadata and narrative reserialisation are handled by the
    # gateway. Bind all clinical fields without copying values into the index.
    paths = {path: [[c.get('system'), c['code']] for c in part.get('code', {}).get('coding', [])
                    if c.get('code')] for path, part in _parts(record)}
    clocks = [record[key] for key in ('effectiveDateTime', 'effectiveInstant', 'effectiveTiming',
                                      'effectivePeriod') if key in record]
    time = _instant(clocks[0]) if len(clocks) == 1 else None
    content = {k: v for k, v in record.items() if k not in ('meta', 'text')}
    return dict(ref=record['resourceType'] + '/' + record['id'], status=record.get('status'),
                instant=time, paths=paths, sha256=fingerprint(content))


def index_for(records):
    """Pin code membership, ordering and read fingerprints for offline replay."""
    if isinstance(records, Mapping):
        records = records.values()
    entries = []
    for record in records:
        if record['resourceType'] == 'Observation':
            item = _entry(record)
            if version := record.get('meta', {}).get('versionId'):
                item['version'] = version
            entries.append(item)
    entries.sort(key=lambda item: item['ref'])
    if len({item['ref'] for item in entries}) != len(entries):
        raise ValueError('Duplicate observation in snapshot')
    return entries


def _bounds(args):
    if not _VALIDATOR.is_valid(args) or any(type(args[k]) is not int for k in ('offset', 'limit') if k in args):
        raise ToolInputError('Expected exact code, optional system, status, instant bounds and valid paging')
    start, end = _instant(args.get('start')), _instant(args.get('end'))
    for key, bound in (('start', start), ('end', end)):
        if bound is None and (key in args or key + '_inclusive' in args):
            raise ToolInputError('Supply a full event timestamp with seconds and offset for each requested bound')
    if start and end and start > end:
        raise ToolInputError('The start instant is after the end')
    return start, end


def _matched_paths(item, query):
    return [path for path, codes in item['paths'].items()
            if any(code == query['code'] and ('system' not in query or system == query['system'])
                   for system, code in codes)]


def coverage_key(query):
    """Normalise membership predicates only. Paging and ordering do not change the set."""
    start, end = _bounds(query)
    scope = {key: query[key] for key in ('code', 'system', 'status') if key in query}
    if start:
        scope.update(start=start, start_inclusive=query.get('start_inclusive', True))
    if end:
        scope.update(end=end, end_inclusive=query.get('end_inclusive', False))
    return fingerprint(scope)


def select(index, arguments):
    """Return a private page and ordered read references. Never display this index."""
    start, end = _bounds(arguments)
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 10)
    order = arguments.get('order', 'desc')
    query = {k: v for k, v in arguments.items() if k not in ('limit', 'offset')}
    timed, uncertain = [], []
    status_uncertain_count = 0
    for item in index:
        if not _matched_paths(item, query):
            continue
        stamp = item['instant']
        if stamp:
            if start and (stamp < start or (stamp == start and not query.get('start_inclusive', True))):
                continue
            if end and (stamp > end or (stamp == end and not query.get('end_inclusive', False))):
                continue
        if item['status'] == 'unknown' or item['status'] not in _STATUSES:
            status_uncertain_count += 1
        if 'status' in query and item['status'] != query['status']:
            continue
        (timed if stamp else uncertain).append(item)

    # index_for is in stable reference order. A tie-breaker never proves chronology.
    timed.sort(key=lambda item: item['instant'], reverse=order == 'desc')
    matches = timed if start or end else timed + uncertain
    if offset > len(matches):
        raise ToolInputError('Offset exceeds the number of matching observations')
    selected = matches[offset:offset+limit]
    stop = offset + len(selected)

    def tie(i):
        return 0 < i < len(timed) and timed[i-1]['instant'] == timed[i]['instant']

    page = dict(name=NAME, version=VERSION, query=query, order=order, offset=offset, limit=limit,
                total=len(matches), next_offset=stop if stop < len(matches) else None,
                scope='Parent records with exact coded matches in this snapshot. Uncoded findings are outside this search.',
                time_uncertain_count=len(uncertain), status_uncertain_count=status_uncertain_count,
                tie_before=tie(offset), tie_after=tie(stop), rows=selected)
    return page, [item['ref'] for item in selected]


def _project(record, item, query):
    matched = _matched_paths(item, query)
    pairs = [*_times(record), ('Encounter', _reference(record.get('encounter', {})))]
    if item['instant'] is None:
        pairs.append(('Ordering', 'No comparable event instant. Inspect source timing.'))
    for path, part in _parts(record):
        if path != 'Observation' and path not in matched and 'Observation' not in matched:
            continue
        if path != 'Observation':
            pairs.append((path, _concept(part.get('code', {}))))
        for system, code in item['paths'][path]:
            pairs.append((path + '.code', f'{system}|{code}' if system else code))
        pairs.extend(_finding(path + ' result', part))
        quantity = part.get('valueQuantity', {})
        if quantity.get('code'):
            pairs.append((path + ' unit code', (quantity.get('system') or '') + '|' + quantity['code']))
    row = _row(record, _concept(record.get('code', {})) or 'Observation', pairs)
    row['matched_paths'] = matched
    return row


def page_result(page, records):
    """Rebuild matched rows only from the exact verified source reads, in order."""
    if len(records) != len(page['rows']):
        raise InfrastructureError('Observation page read count mismatch')
    rows = []
    for item, record in zip(page['rows'], records, strict=True):
        if record.get('resourceType') != 'Observation' or not record.get('id'):
            raise InfrastructureError('Expected a verified Observation read')
        actual = _entry(record)
        if 'version' in item:
            actual['version'] = record.get('meta', {}).get('versionId')
        if actual != item:
            raise InfrastructureError('Observation read differs from the pinned snapshot')
        # Rebuild from source order even if the private index was saved with sorted JSON keys.
        rows.append(_project(record, actual, page['query']))
    sources = [receipt for record in records for receipt in record_ids(resources({'fhir': record}))]
    return dict(http_status=200, view=dict(page, rows=rows), sources=sources)


def search(records, arguments):
    """Pure projection for callers that already have the complete, verified chart."""
    if isinstance(records, Mapping):
        records = records.values()
    records = list(records)
    page, reads = select(index_for(records), arguments)
    by_ref = {r['resourceType'] + '/' + r['id']: r for r in records if r['resourceType'] == 'Observation'}
    return page_result(page, [by_ref[ref] for ref in reads])['view']
