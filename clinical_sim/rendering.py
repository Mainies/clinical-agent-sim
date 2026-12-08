"""Deterministic presentation of already authorised results. No chart inference."""
import base64
import copy
import json

from .clinical_views import record_qualifiers
from .provenance import record_ids

_LOCAL = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/'
_LEGACY_TIMED_FIELDS = {
    'source-pointer': 'valueString', 'source-row': 'valueString', 'time-assurance': 'valueString',
    'observed-hour': 'valueDecimal', 'available-hour': 'valueDecimal',
}
_TIMED_FIELDS = {
    **_LEGACY_TIMED_FIELDS, 'clock-basis': 'valueCode', 'stored-clock': 'valueDateTime',
}


def dense(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def strings(value, path=''):
    if isinstance(value, (list, dict)):
        for key, child in (enumerate(value) if isinstance(value, list) else value.items()):
            yield from strings(child, path + '/' + str(key).replace('~', '~0').replace('/', '~1'))
    elif isinstance(value, str):
        yield value, path


def compact_resource(original):
    resource = copy.deepcopy(original)
    attachments = [x.get('attachment', {}) for x in resource.get('content', []) if isinstance(x, dict)]
    for attachment in attachments + resource.get('presentedForm', []):
        if attachment.get('contentType', '').split(';')[0] == 'text/plain' and 'data' in attachment:
            attachment['decodedUTF8'] = base64.b64decode(attachment.pop('data'), validate=True).decode()
    # Keep all qualifiers. Replace only exact repeated long strings in source
    # rows with a local pointer. Never deduplicate across evidence records.
    paths = {v: p for v, p in strings(resource) if len(v) >= 80 and not p.startswith('/extension/')}
    for ext in resource.get('extension', []):
        if not ext.get('url', '').endswith('/source-row') or 'valueString' not in ext:
            continue
        try:
            row = json.loads(ext['valueString'])
        except ValueError:
            continue
        if isinstance(row, dict) and dense(row) == ext['valueString']:
            for key, value in row.items():
                if isinstance(value, str) and value in paths:
                    row[key] = {'sameTextAt': paths[value]}
            if len(dense(row)) < len(dense(ext['valueString'])):
                del ext['valueString']
                ext['sourceFields'] = row
    # Present values, uncertainty and timing before metadata and provenance.
    first = ('resourceType', 'id', 'status', 'code', 'effectiveDateTime', 'effectivePeriod',
             'issued', 'valueQuantity', 'valueString', 'dataAbsentReason', 'interpretation',
             'referenceRange', 'component', 'note')
    return {**{k: resource[k] for k in first if k in resource}, **resource}


def qualifier_lines(record):
    """Make consequential modifiers legible while retaining the exact FHIR source."""
    qualifiers = record_qualifiers(record)
    if qualifiers.get('do_not_perform'):
        yield 'Do not perform this order'
    for unit in qualifiers.get('units', []):
        yield 'Source unit ' + dense(unit)
    if 'clock_basis' in qualifiers:
        yield 'Deidentified wall clock. Offset is synthetic.'
    if 'stored_clock' in qualifiers:
        yield 'Stored (documentation proxy) ' + dense(qualifiers['stored_clock'])


def resource_text(original, *, qualifiers=True):
    """A citation followed by labelled fields, retaining uncommon FHIR shapes."""
    record = compact_resource(original)
    if 'id' not in record:
        return dense(record)  # A search warning may be an anonymous OperationOutcome.
    lines = ["[" + record.pop('resourceType') + "/" + record.pop('id') + "]"]
    if qualifiers:
        lines.extend(qualifier_lines(original))
    for key, value in record.items():
        if key == 'valueQuantity' and set(value) <= {'value', 'unit', 'comparator'} and 'value' in value:
            number = str(value.get('comparator', '')) + dense(value['value'])
            lines.append('valueQuantity ' + number + (' ' + dense(value['unit']) if 'unit' in value else ''))
        elif key == 'extension':
            lines.extend('extension ' + dense(ext) for ext in value)
        else:
            lines.append(key + ' ' + dense(value))
    return '\n'.join(lines)


def clinical_row(resource, *, qualifiers=True):
    """Shorten known local timing extensions. Preserve all clinical fields and the source row.

    Return None for unfamiliar shapes so callers can display the ordinary compact record.
    In particular, an administration timestamp says nothing about whether a dose was given.
    """
    if (resource.get('resourceType') not in ('Observation', 'MedicationAdministration')
            or not resource.get('id') or 'modifierExtension' in resource):
        return None
    fields = {}
    supported = _TIMED_FIELDS if qualifiers else _LEGACY_TIMED_FIELDS
    for ext in resource.get('extension', []):
        url = ext.get('url', '')
        key = url.removeprefix(_LOCAL)
        value_key = supported.get(key)
        if (not url.startswith(_LOCAL) or key in fields or value_key is None
                or set(ext) != {'url', value_key}):
            return None
        fields[key] = ext[value_key]
    if not {'source-row', 'time-assurance', 'observed-hour'} <= fields.keys():
        return None

    # Keep the original JSON verbatim, including nulls, precision and free text.
    # Avoid parsing an embedded row as authoritative FHIR or reinterpreting its units.
    source = fields.pop('source-row')
    if not isinstance(source, str) or '\n' in source or '\r' in source:
        return None
    try:
        if not isinstance(json.loads(source), dict):
            return None
    except ValueError:
        return None

    row = dict(resource)
    ref = row.pop('resourceType') + '/' + row.pop('id')
    del row['extension']
    # Only omit a plain patient link in this already patient-scoped view.
    if set(row.get('subject', {})) == {'reference'} and row['subject']['reference'].startswith('Patient/'):
        del row['subject']
    period = row.get('effectivePeriod')
    if period == {'extension': [{'url': _LOCAL + 'observed-hour', 'valueDecimal': fields['observed-hour']}]}:
        del row['effectivePeriod']  # Same relative event clock, with no additional period information.
    # Put the recorded event or measurement ahead of server and coding metadata.
    # Keep structured values intact, especially comparators, units and missing reasons.
    primary = ('medicationCodeableConcept', 'medicationReference', 'code', 'status',
               'valueQuantity', 'valueString', 'dataAbsentReason', 'interpretation',
               'referenceRange', 'dosage', 'note', 'component')
    if qualifiers:
        primary += ('effectiveDateTime', 'effectiveInstant')
    lines = [f'[{ref}]']
    if qualifiers:
        lines.extend(qualifier_lines(resource))
    lines.extend(key + ' ' + dense(row.pop(key)) for key in primary if key in row)
    lines.extend(['Timing and source ' + dense(fields), 'Source row ' + source])
    if row:
        lines.append('Other fields ' + dense(row))
    return '\n'.join(lines)


class ObservationRenderer:
    version = '2'

    def __init__(self, mode, *, version=None):
        # Replay the original presentation byte for byte when auditing old traces.
        if version is not None:
            if version not in ('1', '2'):
                raise ValueError('Unsupported renderer version')
            self.version = version
        if mode not in ('raw_fhir', 'compact', 'clinical_list'):
            raise ValueError('Unknown renderer')
        self.mode = mode

    def project(self, operation, result, index):
        """A custom renderer can override this to declare its exact represented subset."""
        content = self.render(operation, result)
        represented = record_ids(index) if type(self).render is ObservationRenderer.render else None
        return content, represented

    def render(self, operation, result):
        if 'view' in result:
            page = result['view']
            lines = [dense({k: v for k, v in page.items() if k != 'rows'})]
            for row in page['rows']:
                lines.append('[' + row['ref'] + '] ' + dense({k: v for k, v in row.items() if k != 'ref'}))
            return '\n'.join(lines)
        if self.mode == 'raw_fhir' or operation == 'fhir_read' or 'fhir' not in result:
            return json.dumps(result, ensure_ascii=False)
        body = result['fhir']
        if body.get('resourceType') != 'Bundle':
            return dense(result)
        page = {k: v for k, v in body.items() if k not in ('entry', 'id', 'meta', 'link')}
        page['link'] = [link for link in body.get('link', []) if link.get('relation') != 'self']
        lines = ['Search page ' + dense(page)]
        explained = False
        for entry in body.get('entry', []):
            metadata = {k: v for k, v in entry.items() if k not in ('resource', 'fullUrl')}
            # Preserve URNs because other resources may use them as references.
            if entry.get('fullUrl', '').startswith('urn:'):
                metadata['fullUrl'] = entry['fullUrl']
            if metadata:
                lines.append('Entry ' + dense(metadata))
            if 'resource' in entry:
                record = entry['resource']
                qualifiers = self.version != '1'
                row = clinical_row(record, qualifiers=qualifiers) if self.mode == 'clinical_list' else None
                if row is not None and not explained:
                    lines.append('Clinical list. Local hour offsets are relative to admission. '
                                 'Check timing assurance and original event wording. A medication event '
                                 'alone does not confirm a dose. For full FHIR use fhir_read if enabled.')
                    explained = True
                lines.append(row if row is not None else resource_text(record, qualifiers=qualifiers))
        return '\n'.join(lines)
