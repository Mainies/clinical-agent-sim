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


def page_result(name, offset, total, records):
    """Also used offline to check a page against its recorded, validated reads."""
    rows = build_views(records)[name]
    if len(rows) != len(records):
        raise ValueError('A source did not project into the requested view')
    end = offset + len(rows)
    page = dict(name=name, version=VERSION, offset=offset, total=total,
                next_offset=end if end < total else None, rows=rows)
    sources = [receipt for record in records for receipt in record_ids(resources({'fhir': record}))]
    return dict(http_status=200, view=page, sources=sources)


def membership(records):
    return {key: [row['ref'] for row in rows] for key, rows in build_views(records).items()}


def read_page(access, arguments, timeout):
    name, offset, limit = parameters(arguments)
    # The complete, immutable published bundle defines membership. No candidate
    # can choose a patient, supply a reference list or extend the snapshot.
    if access.view_index is None:
        access.view_index = membership(list(access.expected.values()))
    index = access.view_index[name]
    if offset > len(index):
        raise ToolInputError('Offset exceeds the number of rows in this view')
    records = read_sources(access, index[offset:offset + limit], timeout)
    return page_result(name, offset, len(index), records)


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
