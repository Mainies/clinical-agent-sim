"""Serve and replay scoped chart review pages against a pinned, private index.

A row can depend on additional records. Re-read those as well, but credit only
the displayed rows as evidence delivered to the model.
"""
from collections import defaultdict
import re

from .chart_operations import (
    OPERATION_NAMES, VERSION, build_operations, dependency_index, legacy_medications, medication_rows,
)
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
    return any(query in str(value).casefold() for value in values) or (
        bool(row.get('preview')) and matches(row['preview'], query))


def verify_preview_membership(index, selected):
    """Counts and preview choice are directory metadata, independent of event status."""
    linked = defaultdict(list)
    for item in index['medication_events']:
        row = item['row']
        if row['order_ref']:
            linked[row['order_ref']].append(row)
    for item in selected:
        row = item['row']
        if row['ref'].startswith('MedicationRequest/'):
            events = linked[row['ref']]
            preview = events[0] if events else None
            dependencies = {preview['ref']} if preview else set()
            for displayed in (row, preview):
                if displayed and displayed.get('medication_source'):
                    dependencies.add(displayed['medication_source']['ref'])
            if (row.get('linked_count') != len(events) or row.get('preview') != preview
                    or item['dependencies'] != sorted(dependencies)):
                raise InfrastructureError('Medication preview differs from pinned event membership')


def select(index, arguments, *, version=VERSION):
    name, query = arguments.get('view'), arguments.get('query', '')
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 10)
    if (set(arguments) - {'view', 'query', 'offset', 'limit', 'order_ref'} or name not in OPERATION_NAMES
            or name not in index
            or not isinstance(query, str) or len(query) > QUERY_LIMIT
            or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10):
        raise ToolInputError('Expected a chart review view, optional short text, offset >= 0 and limit 1–10')
    query = query.strip().casefold()
    order = arguments.get('order_ref')
    if 'order_ref' in arguments and (
            name != 'medication_events' or version not in ('4', VERSION) or not isinstance(order, str)
            or not re.fullmatch(r'MedicationRequest/[A-Za-z0-9.\-]{1,64}', order)
            or not any(item['row']['ref'] == order for item in index['medication_review'])):
        raise ToolInputError('Use a chart MedicationRequest/id as order_ref only with medication_events')
    matching = [item for item in index[name] if (not order or item['row'].get('order_ref') == order)
                and (not query or matches(item['row'], query))]
    if offset > len(matching):
        raise ToolInputError('Offset exceeds the number of matching rows')
    selected = matching[offset:offset+limit]
    if version in ('4', VERSION) and name == 'medication_review':
        verify_preview_membership(index, selected)
    refs = [item['row']['ref'] for item in selected]
    reads = list(dict.fromkeys(refs + [ref for item in selected for ref in item['dependencies']]))
    end = offset + len(selected)
    page = dict(name=name, version=version, query=query, offset=offset, total=len(matching),
                next_offset=end if end < len(matching) else None, rows=[item['row'] for item in selected])
    if order:
        page['order_ref'] = order
    return page, reads


def without_version(row):
    stripped = {k: v for k, v in row.items() if k != 'version'}
    if row.get('preview'):
        stripped['preview'] = without_version(row['preview'])
    if row.get('medication_source'):
        stripped['medication_source'] = without_version(row['medication_source'])
    return stripped


def project_page(page, records):
    if page['name'] == 'medication_review':
        if page['version'] in ('2', '3'):
            return legacy_medications(records)
        counts = {row['ref']: row['linked_count'] for row in page['rows'] if 'linked_count' in row}
        return medication_rows(records, pinned_counts=counts, version=page['version'])[0]
    if page['name'] == 'medication_events':
        return medication_rows(records, version=page['version'])[1]
    return build_operations(records)[page['name']]


def page_result(page, reads, records):
    """Recompute displayed rows using exactly the verified reads, including joins."""
    receipts = [receipt for record in records for receipt in record_ids(resources({'fhir': record}))]
    if [r['reference'] for r in receipts] != reads:
        raise InfrastructureError('Chart review reads differ from pinned membership')
    projected = {row['ref']: row for row in project_page(page, records)}
    if page['version'] == '2' and page['name'] == 'lab_trends':
        # Historical pages had only the panel read. Never infer links from
        # today's chart or downgrade a current page after a failed comparison.
        for row in projected.values():
            row.pop('panel_members', None)
    rows = []
    for expected in page['rows']:
        row = projected.get(expected['ref'])
        if row is None or without_version(row) != without_version(expected):
            raise InfrastructureError('Chart review could not reproduce the pinned row')
        rows.append(row)
    # Support receipts bind the underlying reads for replay. They are never
    # rendered or counted as independently observed evidence.
    displayed = {row['ref'] for row in rows}
    displayed.update(row['preview']['ref'] for row in rows if row.get('preview'))
    return dict(http_status=200, view=dict(page, rows=rows),
                sources=[r for r in receipts if r['reference'] in displayed],
                support_receipts=[r for r in receipts if r['reference'] not in displayed])


def read_page(access, arguments, timeout):
    if access.review_index is None:
        access.review_index = index_for(list(access.expected.values()))
    page, reads = select(access.review_index, arguments)
    return page_result(page, reads, read_sources(access, reads, timeout))
