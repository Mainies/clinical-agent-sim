"""Small indexes over already authorised FHIR R4 resources.

Each row points back to one original resource. A medication label can additionally
depend on one exact Medication reference in the same snapshot.
"""
import json
import re

VERSION = '3'
VIEW_NAMES = ('presentation', 'documentation', 'medication_administration')
_LOCAL = 'https://clinical-agent-sim.invalid/fhir/'
_EXT = _LOCAL + 'StructureDefinition/'
_PRESENTATION = {
    ('http://loinc.org', '8661-1'): 'Reported chief complaint',
    ('http://loinc.org', '10154-3'): 'Chief complaint',
    (_LOCAL + 'CodeSystem/nejm-source-section', 'chief_complaint'): 'Chief complaint',
    (_LOCAL + 'CodeSystem/mimic-ed-table', 'triage'): 'ED triage',
}


def _concept(value):
    return value.get('text') or ' · '.join(filter(None, (
        coding.get('display') or coding.get('code') for coding in value.get('coding', [])
    )))


def _reference(value):
    return value.get('display') or value.get('reference')


def record_qualifiers(record):
    """Display modifiers from one visible resource. Never infer units from other results."""
    result = {}
    if isinstance(record.get('doNotPerform'), bool):
        result['do_not_perform'] = record['doNotPerform']
    units = []
    for ext in record.get('extension', []):
        url = ext.get('url')
        if url == _EXT + 'stored-clock' and ext.get('valueDateTime'):
            result['stored_clock'] = ext['valueDateTime']
        if url == _EXT + 'clock-basis' and ext.get('valueCode') == 'deidentified-wall-clock':
            result['clock_basis'] = ext['valueCode']
        if 'valueString' not in record:
            continue
        if url == _EXT + 'source-unit':
            unit = ext.get('valueString')
        elif url == _EXT + 'source-row':
            try:
                source = json.loads(ext.get('valueString', ''))
            except (TypeError, ValueError):
                continue
            unit = source.get('unit') if isinstance(source, dict) else None
        else:
            continue
        if isinstance(unit, str) and unit.strip() and unit not in units:
            units.append(unit)
    if units:
        result['units'] = units
    return result


def record_context(records):
    """Bind display metadata to the same visible source and version as the chart."""
    result = {}
    for record in records:
        if qualifiers := record_qualifiers(record):
            if version := record.get('meta', {}).get('versionId'):
                qualifiers['version'] = version
            result[record['resourceType'] + '/' + record['id']] = qualifiers
    return result


def _quantity(value):
    number = value.get('value')
    amount = str(number) if number is not None else '[value missing]'
    return (value.get('comparator', '') + amount + ' ' + (value.get('unit') or value.get('code', ''))).strip()


def _row(record, title, pairs):
    row = {'ref': record['resourceType'] + '/' + record['id'], 'title': title,
           'fields': [{'label': k, 'value': str(v)} for k, v in pairs if v is not None and v != '']}
    if record.get('status'):
        row['status'] = record['status']
    if version := record.get('meta', {}).get('versionId'):
        row['version'] = version
    if record.get('modifierExtension'):
        row['fields'].insert(0, {'label': 'Caution', 'value': 'Inspect source modifier extensions before interpretation.'})
    return row


def _period(label, period):
    yield label + ' start', period.get('start')
    yield label + ' end', period.get('end')


def _times(record):
    yield 'Effective', record.get('effectiveDateTime') or record.get('effectiveInstant')
    period = record.get('effectivePeriod', {})
    yield from _period('Effective', period)
    yield 'Issued', record.get('issued')
    qualifiers = record_qualifiers(record)
    if 'clock_basis' in qualifiers:
        yield 'Clock basis', 'Deidentified wall clock. Offset is synthetic.'
    yield 'Stored (documentation proxy)', qualifiers.get('stored_clock')
    administration = record['resourceType'] == 'MedicationAdministration'
    labels = {
        _EXT + 'observed-hour': 'Event offset' if administration else 'Observation offset',
        _EXT + 'available-hour': 'Documentation offset' if administration else 'Availability offset',
    }
    # Some imports repeat the same event offset on the effective period.
    top = record.get('extension', [])
    extensions = top + [x for x in period.get('extension', []) if x not in top]
    for url, label in labels.items():
        for ext in extensions:
            if ext.get('url') == url and ext.get('valueDecimal') is not None:
                yield label, f"{ext['valueDecimal']} h from admission"
    for ext in extensions:
        if ext.get('url') == _EXT + 'time-assurance':
            yield 'Timing basis', ext.get('valueString')


def _finding(label, item):
    for key, value in item.items():
        if key == 'valueQuantity':
            yield label, _quantity(value)
        elif key == 'valueCodeableConcept':
            yield label, _concept(value)
        elif key.startswith('value'):
            if isinstance(value, (dict, list)):
                yield label, 'See source for ' + key
            else:
                yield label, value
    for unit in record_qualifiers(item).get('units', []):
        yield 'Source unit' if label == 'Result' else label + ' source unit', unit
    if 'dataAbsentReason' in item:
        yield label + ' (absent)', _concept(item['dataAbsentReason']) or 'Reason unspecified'
    for interpretation in item.get('interpretation', []):
        yield label + ' interpretation', _concept(interpretation)


def _presentation(record):
    if record['resourceType'] == 'Encounter':
        reasons = [_concept(c) for c in record.get('reasonCode', [])]
        reasons.extend(_reference(r) for r in record.get('reasonReference', []))
        if any(reasons):
            return _row(record, 'Encounter reason', [('Reason', r) for r in reasons] +
                        list(_period('Visit', record.get('period', {}))))
        return None
    for coding in record.get('code', {}).get('coding', []):
        title = _PRESENTATION.get((coding.get('system'), coding.get('code')))
        if title:
            pairs = list(_finding('Recorded value', record))
            for component in record.get('component', []):
                label = _concept(component.get('code', {})) or 'Component'
                pairs.extend(_finding(label, component))
            pairs.extend(('Note', n.get('text')) for n in record.get('note', []))
            return _row(record, title, [*pairs, *_times(record)])
    return None


def _documentation(record):
    # This is a document directory. Leave bodies and linked results in their own records.
    if record['resourceType'] == 'DocumentReference':
        description = record.get('description', '')
        if description.strip().casefold() in {'demographics', 'chart scope and provenance'}:
            return None
        attachments = [part['attachment'] for part in record.get('content', []) if 'attachment' in part]
        title = description or _concept(record.get('type', {})) or next(
            (a['title'] for a in attachments if a.get('title')), 'Document')
        pairs = [('Reference created', record.get('date')), ('Document status', record.get('docStatus'))]
        pairs.extend(_period('Service', record.get('context', {}).get('period', {})))
    else:
        title = _concept(record.get('code', {})) or 'Diagnostic report'
        attachments = record.get('presentedForm', [])
        pairs = list(_times(record))
    for attachment in attachments:
        if attachment.get('title') != title:
            pairs.append(('Attachment', attachment.get('title')))
        pairs.extend([('Format', attachment.get('contentType')), ('Attachment created', attachment.get('creation'))])
    return _row(record, title, pairs)


def _event_text(record):
    # Only this explicit field denotes the recorded action. Other notes remain notes.
    for ext in record.get('extension', []):
        if ext.get('url') != _EXT + 'source-row':
            continue
        try:
            row = json.loads(ext.get('valueString', ''))
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict) and isinstance(row.get('event_txt'), str) and row['event_txt']:
            yield row['event_txt']


def medication_index(records):
    """Accept only addressable, exact relative references inside this publication."""
    targets = {}
    for resource in records:
        if resource.get('resourceType') != 'Medication':
            continue
        identity = resource.get('id')
        if (not isinstance(identity, str) or identity in ('.', '..')
                or not re.fullmatch(r'[A-Za-z0-9.-]{1,64}', identity)):
            continue
        ref = 'Medication/' + identity
        if ref in targets:
            raise ValueError('Duplicate Medication resource reference')
        targets[ref] = resource
    return targets


def medication_target(record, targets):
    reference = record.get('medicationReference', {})
    ref = reference.get('reference')
    if isinstance(ref, str) and reference.get('type', 'Medication') == 'Medication':
        return targets.get(ref)


def _medication_row(record, fallback, pairs, targets):
    """Keep the recorded label visible even when the linked definition differs."""
    reference = record.get('medicationReference', {})
    inline = _concept(record.get('medicationCodeableConcept', {}))
    title = inline or _reference(reference) or fallback
    if targets is None or 'medicationReference' not in record:
        # Historical clinical v2 and chart review v2–4 used record-local titles.
        return _row(record, title, pairs)
    target = medication_target(record, targets)
    if target is None:
        return _row(record, title + ' (unresolved medication reference)', pairs)

    linked = _concept(target.get('code', {}))
    details = []
    # A literal reference selects the definition. Compare business identifiers
    # only within the same explicit namespace, without copying their values.
    identifier = reference.get('identifier', {})
    if identifier.get('system') and identifier.get('value'):
        same_system = [item['value'] for item in target.get('identifier', [])
                       if item.get('system') == identifier['system'] and item.get('value')]
        if same_system and identifier['value'] not in same_system:
            details.append(('Caution', 'Medication identifier differs from the referenced definition. Verify identity.'))
    if inline:
        details.append(('Caution', 'Both an inline medicine and a reference are present. Inspect both sources.'))
        details.append(('Referenced medicine', linked))
    elif linked:
        title = linked
    if not linked:
        details.append(('Caution', 'Referenced Medication has no recorded name or code.'))
    if target.get('modifierExtension') or target.get('status') == 'entered-in-error':
        details.append(('Caution', 'Inspect the referenced Medication status and modifiers before interpretation.'))
    if reference.get('display') and reference['display'] != title:
        details.append(('Differing reference display', reference['display']))
    row = _row(record, title, [*details, *pairs])
    row['medication_source'] = {'ref': reference['reference']}
    if version := target.get('meta', {}).get('versionId'):
        row['medication_source']['version'] = version
    return row


def _administration(record, targets=None):
    events = list(_event_text(record))
    pairs = [('Event', event) for event in events]
    pairs.extend(('Status reason', _concept(reason)) for reason in record.get('statusReason', []))
    for note in record.get('note', []):
        if note.get('text') not in events:
            pairs.append(('Note', note.get('text')))
        pairs.append(('Note time', note.get('time')))
    dosage = record.get('dosage', {})
    pairs.append(('Dosage text', dosage.get('text')))
    for key in ('route', 'site', 'method'):
        pairs.append((key.capitalize(), _concept(dosage.get(key, {}))))
    for key, label in [('dose', 'Recorded dose'), ('rateQuantity', 'Rate')]:
        if key in dosage:
            pairs.append((label, _quantity(dosage[key])))
    if ratio := dosage.get('rateRatio'):
        parts = [_quantity(ratio.get(k, {})) for k in ('numerator', 'denominator')]
        pairs.append(('Rate', ' / '.join(parts)))
    return _medication_row(record, 'Medication event', [*pairs, *_times(record)], targets)


def build_views(records: list[dict], *, version=VERSION) -> dict:
    """Stable reference order supports paging across independently fetched records."""
    records = list(records)
    targets = medication_index(records) if version == VERSION else None
    views = {name: [] for name in VIEW_NAMES}
    seen = set()
    for record in records:
        kind = record.get('resourceType')
        if kind in ('Observation', 'Encounter'):
            name, row = 'presentation', _presentation(record)
        elif kind in ('DocumentReference', 'DiagnosticReport'):
            name, row = 'documentation', _documentation(record)
        elif kind == 'MedicationAdministration':
            name, row = 'medication_administration', _administration(record, targets)
        else:
            continue
        if row is None:
            continue
        if row['ref'] in seen:
            raise ValueError('Duplicate clinical view resource reference')
        seen.add(row['ref'])
        views[name].append(row)
    for rows in views.values():
        rows.sort(key=lambda row: row['ref'])
    return views
