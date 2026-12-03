"""Deterministic presentation of already authorised results. No chart inference."""
import base64
import copy
import json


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


def resource_text(original):
    """A citation followed by labelled fields, retaining uncommon FHIR shapes."""
    record = compact_resource(original)
    if 'id' not in record:
        return dense(record)  # A search warning may be an anonymous OperationOutcome.
    lines = ["[" + record.pop('resourceType') + "/" + record.pop('id') + "]"]
    for key, value in record.items():
        if key == 'valueQuantity' and set(value) <= {'value', 'unit', 'comparator'} and 'value' in value:
            number = str(value.get('comparator', '')) + dense(value['value'])
            lines.append('valueQuantity ' + number + (' ' + dense(value['unit']) if 'unit' in value else ''))
        elif key == 'extension':
            lines.extend('extension ' + dense(ext) for ext in value)
        else:
            lines.append(key + ' ' + dense(value))
    return '\n'.join(lines)


class ObservationRenderer:
    version = '1'

    def __init__(self, mode):
        if mode not in ('raw_fhir', 'compact'):
            raise ValueError('Unknown renderer')
        self.mode = mode

    def render(self, operation, result):
        if self.mode == 'raw_fhir' or operation == 'fhir_read' or 'fhir' not in result:
            return json.dumps(result, ensure_ascii=False)
        body = result['fhir']
        if body.get('resourceType') != 'Bundle':
            return dense(result)
        page = {k: v for k, v in body.items() if k not in ('entry', 'id', 'meta', 'link')}
        page['link'] = [link for link in body.get('link', []) if link.get('relation') != 'self']
        lines = ['Search page ' + dense(page)]
        for entry in body.get('entry', []):
            metadata = {k: v for k, v in entry.items() if k not in ('resource', 'fullUrl')}
            # Preserve URNs because other resources may use them as references.
            if entry.get('fullUrl', '').startswith('urn:'):
                metadata['fullUrl'] = entry['fullUrl']
            if metadata:
                lines.append('Entry ' + dense(metadata))
            if 'resource' in entry:
                lines.append(resource_text(entry['resource']))
        return '\n'.join(lines)
