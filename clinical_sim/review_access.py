"""Serve and replay scoped chart review pages against a pinned, private index.

A row can depend on additional records. Re-read those as well, but credit only
the displayed rows as evidence delivered to the model.
"""
from .chart_operations import OPERATION_NAMES, VERSION, build_operations, dependency_index
from .evidence import resources
from .fhir_access import InfrastructureError, ToolInputError
from .provenance import record_ids
from .view_access import read_sources

QUERY_LIMIT = 128


def index_for(records):
    """Retain order and projected filter fields for offline reconstruction."""
    linked = dependency_index(records)
    return {
        name: [dict(row=row, dependencies=sorted(linked.get(row['ref'], ())))
               for row in rows]
        for name, rows in build_operations(records).items()
    }


def matches(row, query):
    values = [row['title'], row.get('status', '')]
    for field in row['fields']:
        values.extend((field['label'], field['value']))
    return any(query in str(value).casefold() for value in values)


def select(index, arguments):
    name, query = arguments.get('view'), arguments.get('query', '')
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 10)
    if (set(arguments) - {'view', 'query', 'offset', 'limit'} or name not in OPERATION_NAMES
            or not isinstance(query, str) or len(query) > QUERY_LIMIT
            or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10):
        raise ToolInputError('Expected a chart review view, optional short text, offset >= 0 and limit 1–10')
    query = query.strip().casefold()
    matching = [item for item in index[name] if not query or matches(item['row'], query)]
    if offset > len(matching):
        raise ToolInputError('Offset exceeds the number of matching rows')
    selected = matching[offset:offset+limit]
    refs = [item['row']['ref'] for item in selected]
    reads = list(dict.fromkeys(refs + [ref for item in selected for ref in item['dependencies']]))
    end = offset + len(selected)
    page = dict(name=name, version=VERSION, query=query, offset=offset, total=len(matching),
                next_offset=end if end < len(matching) else None, rows=[item['row'] for item in selected])
    return page, reads


def without_version(row):
    return {k: v for k, v in row.items() if k != 'version'}


def page_result(page, reads, records):
    """Recompute displayed rows using exactly the verified reads, including joins."""
    receipts = [receipt for record in records for receipt in record_ids(resources({'fhir': record}))]
    if [r['reference'] for r in receipts] != reads:
        raise InfrastructureError('Chart review reads differ from pinned membership')
    projected = {row['ref']: row for row in build_operations(records)[page['name']]}
    rows = []
    for expected in page['rows']:
        row = projected.get(expected['ref'])
        if row is None or without_version(row) != without_version(expected):
            raise InfrastructureError('Chart review could not reproduce the pinned row')
        rows.append(row)
    # Support receipts bind the underlying reads for replay. They are never
    # rendered or counted as independently observed evidence.
    return dict(http_status=200, view=dict(page, rows=rows),
                sources=receipts[:len(rows)], support_receipts=receipts[len(rows):])


def read_page(access, arguments, timeout):
    if access.review_index is None:
        access.review_index = index_for(list(access.expected.values()))
    page, reads = select(access.review_index, arguments)
    return page_result(page, reads, read_sources(access, reads, timeout))
