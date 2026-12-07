"""Pure projections over one complete, authorised chart snapshot.

One row identifies one record. Order counts also depend on explicitly linked
administrations. Call dependencies before rebuilding a page from verified reads.
Neither ordering nor membership depends on server metadata or retrieval order.
"""
from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timezone
import json
import math

from .clinical_views import (
    _EXT, _administration, _concept, _documentation, _finding, _quantity,
    _reference, _row, _times,
)
from .navigation import observation_categories

VERSION = '1'
OPERATION_NAMES = ('recent_documents', 'medication_review', 'lab_trends')


def _ref(record):
    return record['resourceType'] + '/' + record['id']


def _records(records):
    return records.values() if isinstance(records, Mapping) else records


def _field(row, label, value):
    if value:
        row['fields'].append(dict(label=label, value=str(value)))


def _calendar(value):
    """Sort days together. Display undetermined times last within their day."""
    if value:
        try:
            if len(value) == 10:
                return (0, -date.fromisoformat(value).toordinal(), 'date')
            instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if instant.tzinfo:
                utc = instant.astimezone(timezone.utc)
                return (0, -utc.toordinal(), 'at', -utc.hour, -utc.minute, -utc.second, -utc.microsecond)
        except (ValueError, OverflowError):
            pass
    return (3, 0)


def _mark_precision(row, key):
    if key[0] == 0 and key[2] == 'date':
        _field(row, 'Ordering', 'Date only. Time zone and order within this day are unknown.')


def _event_time(record):
    """Relative clocks can only order events within the same encounter."""
    period = record.get('effectivePeriod', {})
    key = _calendar(record.get('effectiveDateTime') or record.get('effectiveInstant') or period.get('start'))
    if key[0] != 3:
        return key
    hours = {e['valueDecimal'] for e in record.get('extension', []) + period.get('extension', [])
             if e.get('url') == _EXT+'observed-hour' and isinstance(e.get('valueDecimal'), (int, float))
             and math.isfinite(e['valueDecimal'])}
    encounter = (record.get('encounter') or record.get('context', {})).get('reference')
    if len(hours) == 1 and encounter:
        return (2, encounter, -hours.pop())
    return key


def _documents(records):
    rows = []
    for record in records:
        if record['resourceType'] not in ('DocumentReference', 'DiagnosticReport'):
            continue
        row = _documentation(record)
        if row is None:
            continue
        document = record['resourceType'] == 'DocumentReference'
        value = record.get('date' if document else 'issued')
        basis = 'Reference created' if document else 'Issued'
        if not value:
            dates = {f['value'] for f in row['fields'] if f['label'] == 'Attachment created'}
            if len(dates) == 1:
                value, basis = dates.pop(), 'Attachment created'
        key = _calendar(value)
        _mark_precision(row, key)
        _field(row, 'Sorted by', basis if key[0] != 3 else 'No sortable document time')
        for author in record.get('author', []):
            _field(row, 'Author', _reference(author))
        for encounter in (record.get('context', {}).get('encounter', []) if document
                          else [record.get('encounter', {})]):
            _field(row, 'Encounter', _reference(encounter))
        rows.append((key, row['ref'], row))
    return [row for _, _, row in sorted(rows)]


def _request(event):
    # Absolute, contained, identifier-only and versioned references require a
    # resolver. Never join by suffix, display text, route or medication name.
    return event.get('request', {}).get('reference')


def _order(record, events):
    title = (_concept(record.get('medicationCodeableConcept', {}))
             or _reference(record.get('medicationReference', {})) or 'Medication order')
    pairs = [('Authored', record.get('authoredOn')), ('Intent', record.get('intent')),
             ('Do not perform', record.get('doNotPerform')),
             ('Encounter', _reference(record.get('encounter', {})))]
    for instruction in record.get('dosageInstruction', []):
        pairs.extend([('Instruction', instruction.get('text')), ('Route', _concept(instruction.get('route', {}))),
                      ('As needed', instruction.get('asNeededBoolean')),
                      ('As needed for', _concept(instruction.get('asNeededCodeableConcept', {})))])
        for dose in instruction.get('doseAndRate', []):
            if 'doseQuantity' in dose:
                pairs.append(('Ordered dose', _quantity(dose['doseQuantity'])))
            elif 'doseRange' in dose:
                for bound in ('low', 'high'):
                    if bound in dose['doseRange']:
                        pairs.append(('Dose '+bound, _quantity(dose['doseRange'][bound])))
    counts = Counter(event.get('status') or 'missing status' for event in events)
    summary = ', '.join(f'{n} {status}' for status, n in sorted(counts.items()))
    pairs.append(('Linked events', summary or 'No linked administration in this snapshot'))
    return _row(record, title, pairs)


def _medication_links(records):
    orders = {_ref(r): r for r in records if r['resourceType'] == 'MedicationRequest'}
    linked = defaultdict(list)
    for event in records:
        if event['resourceType'] == 'MedicationAdministration':
            request = _request(event)
            linked[request if request in orders else None].append(event)
    return orders, linked


def _medications(records):
    orders, linked = _medication_links(records)
    rows = []
    for ref in [*sorted(orders, key=lambda k: (_calendar(orders[k].get('authoredOn')), k)), None]:
        if ref:
            order = _order(orders[ref], linked[ref])
            _mark_precision(order, _calendar(orders[ref].get('authoredOn')))
            rows.append(order)
        for event in sorted(linked[ref], key=lambda e: (_event_time(e), _ref(e))):
            row = _administration(event)
            _mark_precision(row, _event_time(event))
            _field(row, 'Order link', ref or 'No resolved request in this snapshot')
            if not ref and _request(event):
                _field(row, 'Recorded request', _request(event))
            _field(row, 'Encounter', _reference(event.get('context', {})))
            rows.append(row)
    return rows


def _source_unit(record):
    """MIMIC can preserve a qualified result as text with the unit only in source-row."""
    for ext in record.get('extension', []):
        if ext.get('url') != _EXT+'source-row':
            continue
        try:
            source = json.loads(ext.get('valueString', ''))
        except (TypeError, ValueError):
            continue
        if isinstance(source, dict) and isinstance(source.get('unit'), str):
            yield source['unit']


def _series(record):
    """Conservative display grouping only. No conversions, deltas or equivalence claims."""
    codes = sorted({c['system']+'|'+c['code'] for c in record.get('code', {}).get('coding', [])
                    if c.get('system') and c.get('code')})
    quantity = record.get('valueQuantity', {})
    unit = quantity.get('unit') or quantity.get('code')
    if not codes or not unit or record.get('component'):
        return _ref(record)
    coded_unit = quantity.get('system', '')+'|'+quantity.get('code', '')
    return ' + '.join(codes)+' · '+unit+(' ('+coded_unit+')' if coded_unit != '|' else '')


def _ranges(item):
    ranges = item.get('referenceRange', [])
    # Flattening several ranges, or dropping age/population/type qualifiers,
    # can make a bound look universally applicable. Keep these in the source.
    if len(ranges) > 1 or any(set(bounds) - {'low', 'high', 'text', 'id'} for bounds in ranges):
        yield 'Reference', 'See source for multiple or qualified reference ranges.'
        return
    for bounds in ranges:
        yield 'Reference', bounds.get('text')
        for bound in ('low', 'high'):
            if bound in bounds:
                yield 'Reference '+bound, _quantity(bounds[bound])


def _labs(records):
    rows = []
    for record in records:
        if record['resourceType'] != 'Observation' or 'laboratory' not in observation_categories(record):
            continue
        title = _concept(record.get('code', {})) or 'Laboratory observation'
        series = _series(record)
        key = _event_time(record)
        pairs = [('Series', series), *_finding('Result', record), *_times(record),
                 ('Encounter', _reference(record.get('encounter', {}))), *_ranges(record)]
        if key[0] == 3:
            pairs.append(('Ordering', 'No sortable observation time'))
        if 'valueString' in record:
            pairs.extend(('Source unit', unit) for unit in _source_unit(record))
        for part in record.get('component', []):
            label = _concept(part.get('code', {})) or 'Component'
            pairs.extend(_finding(label, part))
            pairs.extend((label+' '+k, v) for k, v in _ranges(part))
        pairs.extend(('Note', note.get('text')) for note in record.get('note', []))
        row = _row(record, title, pairs)
        _mark_precision(row, key)
        rows.append((series, key, row['ref'], row))
    return [row for _, _, _, row in sorted(rows)]


def build_operations(records):
    records = list(_records(records))
    if len({_ref(r) for r in records}) != len(records):
        raise ValueError('Duplicate chart operation reference')
    return dict(recent_documents=_documents(records), medication_review=_medications(records),
                lab_trends=_labs(records))


def dependency_index(records):
    """Index explicit medication edges both ways, with empty lists for independent rows."""
    _, linked = _medication_links(list(_records(records)))
    index = defaultdict(list)
    for request, events in linked.items():
        if request:
            for event in events:
                ref = _ref(event)
                index[request].append(ref)
                index[ref].append(request)
    return index


def dependencies(name, row, records):
    """Additional reads for this row, determined from the complete pinned snapshot."""
    if name not in OPERATION_NAMES:
        raise ValueError('Unknown chart operation')
    if name != 'medication_review':
        return []
    return sorted(dependency_index(records)[row['ref']])
