"""Pure projections over one complete, authorised chart snapshot.

One row identifies one record. Order previews additionally identify one event.
Linked counts describe membership of the pinned index, just like page totals.
Neither ordering nor membership depends on server metadata or retrieval order.
"""
from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timezone
import math
import re

from .clinical_views import (
    _EXT, _administration, _concept, _documentation, _finding, _quantity,
    _medication_row, _reference, _row, _times, medication_index, medication_target,
    record_qualifiers,
)
from .navigation import observation_categories

VERSION = '5'
OPERATION_NAMES = ('recent_documents', 'medication_review', 'medication_events', 'lab_trends')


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


def _order(record, summary, targets=None):
    pairs = [('Authored', record.get('authoredOn')), ('Intent', record.get('intent')),
             ('Do not perform', record_qualifiers(record).get('do_not_perform')),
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
    pairs.append(('Linked events', summary or 'No linked administration in this snapshot'))
    return _medication_row(record, 'Medication order', pairs, targets)


def _medication_links(records):
    orders = {_ref(r): r for r in records if r['resourceType'] == 'MedicationRequest'}
    linked = defaultdict(list)
    for event in records:
        if event['resourceType'] == 'MedicationAdministration':
            request = _request(event)
            linked[request if request in orders else None].append(event)
    return orders, linked


def _event_row(event, ref, targets=None):
    row = _administration(event, targets)
    _mark_precision(row, _event_time(event))
    _field(row, 'Order link', ref or 'No resolved request in this snapshot')
    if not ref and _request(event):
        _field(row, 'Recorded request', _request(event))
    _field(row, 'Encounter', _reference(event.get('context', {})))
    return row


def legacy_medications(records):
    """Reconstruct the original interleaved order and event trace format (v2–3)."""
    orders, linked = _medication_links(records)
    rows = []
    for ref in [*sorted(orders, key=lambda k: (_calendar(orders[k].get('authoredOn')), k)), None]:
        if ref:
            counts = Counter(event.get('status') or 'missing status' for event in linked[ref])
            order = _order(orders[ref], ', '.join(f'{n} {status}' for status, n in sorted(counts.items())))
            _mark_precision(order, _calendar(orders[ref].get('authoredOn')))
            rows.append(order)
        for event in sorted(linked[ref], key=lambda e: (_event_time(e), _ref(e))):
            rows.append(_event_row(event, ref))
    return rows


def medication_rows(records, *, pinned_counts=None, version=VERSION):
    """Show one verified example per order. Never extrapolate its status to other events.

    When projecting a page from live reads only the selected preview is fetched.
    Counts then come from the separately checked snapshot directory.
    """
    targets = medication_index(records) if version == VERSION else None
    orders, linked = _medication_links(records)
    events = sorted((e for group in linked.values() for e in group), key=lambda e: (_event_time(e), _ref(e)))
    event_rows, first_by_title, repeats, previews = [], {}, [], {}
    for event in events:
        request = _request(event)
        ref = request if request in orders else None
        row = dict(_event_row(event, ref, targets), order_ref=ref)
        event_rows.append(row)
        if ref:
            previews.setdefault(ref, row)
        elif row['title'] in first_by_title:
            repeats.append(row)
        else:
            # Diversify the directory only. Every row retains its own identity,
            # even when a label is missing or shared by different formulations.
            first_by_title[row['title']] = row

    overview = []
    for ref, record in sorted(orders.items(), key=lambda pair: (_calendar(pair[1].get('authoredOn')), pair[0])):
        count = len(linked[ref]) if pinned_counts is None else pinned_counts[ref]
        label = f'Preview of 1 of {count} in this snapshot' if count else ''
        order = _order(record, label, targets)
        _mark_precision(order, _calendar(record.get('authoredOn')))
        overview.append(dict(order, linked_count=count, preview=previews.get(ref)))
    return overview + list(first_by_title.values()) + repeats, event_rows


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


def _panel_members(record, observations):
    """One hop inside the pinned snapshot. Never resolve by display, URL or identifier."""
    members = record.get('hasMember', [])
    for item in members if isinstance(members, list) else [None]:
        ref = item.get('reference') if isinstance(item, Mapping) else None
        if not ref:
            yield {'unavailable': 'No literal reference supplied'}
        elif (not isinstance(ref, str) or ref in ('Observation/.', 'Observation/..')
              or not re.fullmatch(r'Observation/[A-Za-z0-9.-]{1,64}', ref)):
            yield {'unavailable': 'Unsupported reference format or resource type'}
        elif ref == _ref(record):
            yield {'unavailable': 'Panel references itself'}
        elif ref not in observations:
            yield {'unavailable': 'Observation unavailable in this chart'}
        else:
            yield {'ref': ref}


def _panels(records):
    observations = {_ref(r): r for r in records if r['resourceType'] == 'Observation'}
    return {ref: list(_panel_members(record, observations))
            for ref, record in observations.items()
            if record.get('hasMember') and 'laboratory' in observation_categories(record)}


def _labs(records):
    panels = _panels(records)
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
        for part in record.get('component', []):
            label = _concept(part.get('code', {})) or 'Component'
            pairs.extend(_finding(label, part))
            pairs.extend((label+' '+k, v) for k, v in _ranges(part))
        pairs.extend(('Note', note.get('text')) for note in record.get('note', []))
        row = _row(record, title, pairs)
        if row['ref'] in panels:
            row['panel_members'] = {'version': '1', 'items': panels[row['ref']]}
        _mark_precision(row, key)
        rows.append((series, key, row['ref'], row))
    return [row for _, _, _, row in sorted(rows)]


def build_operations(records):
    records = list(_records(records))
    if len({_ref(r) for r in records}) != len(records):
        raise ValueError('Duplicate chart operation reference')
    overview, events = medication_rows(records)
    return dict(recent_documents=_documents(records), medication_review=overview, medication_events=events,
                lab_trends=_labs(records))


def dependency_index(records):
    """Verify the preview, linked order and definitions of displayed medicines."""
    records = list(_records(records))
    targets = medication_index(records)
    _, linked = _medication_links(records)
    index = defaultdict(list)
    for record in records:
        if record['resourceType'] in ('MedicationRequest', 'MedicationAdministration'):
            if target := medication_target(record, targets):
                index[_ref(record)].append(_ref(target))
    for request, events in linked.items():
        if request:
            preview = _ref(min(events, key=lambda e: (_event_time(e), _ref(e))))
            index[request].append(preview)
            for target in index[preview]:
                if target not in index[request]:
                    index[request].append(target)
            for event in events:
                ref = _ref(event)
                index[ref].append(request)
    for panel, members in _panels(records).items():
        index[panel] = list(dict.fromkeys(m['ref'] for m in members if 'ref' in m))
    return index


def dependencies(name, row, records):
    """Additional reads for this row, determined from the complete pinned snapshot."""
    if name not in OPERATION_NAMES:
        raise ValueError('Unknown chart operation')
    if name not in ('medication_review', 'medication_events', 'lab_trends'):
        return []
    return sorted(dependency_index(records)[row['ref']])
