"""Page the pinned chart index and verify every returned source through the FHIR gateway."""
import time

from .clinical_views import VERSION, VIEW_NAMES, build_views
from .evidence import resources
from .fhir_access import InfrastructureError, ToolInputError
from .provenance import record_ids


def parameters(arguments):
    name = arguments.get('view')
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 10)
    if (set(arguments) - {'view', 'offset', 'limit'} or name not in VIEW_NAMES
            or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10):
        raise ToolInputError('Expected a supported view, nonnegative integer offset and limit from 1 to 10')
    return name, offset, limit


def _targets(rows):
    return {row['ref']: row['medication_source']['ref'] for row in rows if row.get('medication_source')}


def _support(refs, targets):
    return list(dict.fromkeys(targets[ref] for ref in refs if ref in targets))


def page_result(name, offset, total, records, *, version=VERSION, projection=None):
    """Also used offline to check a page against its recorded, validated reads."""
    rows = build_views(records, version=version)[name]
    refs = [row['ref'] for row in rows]
    targets = _targets(rows)
    if projection is not None and version == VERSION:
        pinned = projection.get('medication_targets')
        if not isinstance(pinned, dict):
            raise InfrastructureError('Clinical view is missing its medication index')
        if targets != {ref: pinned[ref] for ref in refs if ref in pinned}:
            raise InfrastructureError('Clinical view medication links differ from pinned membership')
    receipts = [receipt for record in records for receipt in record_ids(resources({'fhir': record}))]
    if [receipt['reference'] for receipt in receipts] != refs + _support(refs, targets):
        raise ValueError('A source did not project into the requested view')
    end = offset + len(rows)
    page = dict(name=name, version=version, offset=offset, total=total,
                next_offset=end if end < total else None, rows=rows)
    result = dict(http_status=200, view=page, sources=receipts[:len(rows)])
    if version == VERSION:
        result['support_receipts'] = receipts[len(rows):]
    return result


def membership(records):
    views = build_views(records)
    index = {key: [row['ref'] for row in rows] for key, rows in views.items()}
    index['medication_targets'] = _targets(views['medication_administration'])
    return index


def read_page(access, arguments, timeout):
    name, offset, limit = parameters(arguments)
    # The complete, immutable published bundle defines membership. No candidate
    # can choose a patient, supply a reference list or extend the snapshot.
    if access.view_index is None:
        access.view_index = membership(list(access.expected.values()))
    index = access.view_index[name]
    if offset > len(index):
        raise ToolInputError('Offset exceeds the number of rows in this view')
    refs = index[offset:offset + limit]
    support = _support(refs, access.view_index['medication_targets'])
    records = read_sources(access, refs + support, timeout)
    return page_result(name, offset, len(index), records, projection=access.view_index)


def read_sources(access, references, timeout):
    deadline = time.monotonic() + timeout
    records = []
    for ref in references:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InfrastructureError('Clinical view deadline exceeded')
        kind, identity = ref.split('/')
        result = access.execute('fhir_read', {'resource_type': kind, 'id': identity}, timeout=remaining)
        records.append(result['fhir'])
    return records
