"""Index retrieved FHIR evidence for private review. Never infer availability here."""
import hashlib
import json


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False))


# Preserve original keys, precision, and absence. A recorded date, an order date,
# an effective time and a release time have different meanings.
TIME_FIELDS = (
    'effectiveDateTime', 'effectiveInstant', 'effectivePeriod', 'effectiveTiming',
    'issued', 'period', 'date', 'recordedDate', 'recorded', 'dateAsserted',
    'authoredOn', 'onsetDateTime', 'onsetPeriod', 'abatementDateTime',
    'abatementPeriod', 'performedDateTime', 'performedPeriod', 'occurrenceDateTime',
    'receivedTime',
)
LOCAL = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/'
TIME_EXTENSIONS = {LOCAL + key for key in ('observed-hour', 'available-hour', 'cutoff-hour', 'time-assurance')}


def source_time(resource):
    """A small index of explicit clocks. The complete resource remains authoritative."""
    fields = {k: resource[k] for k in TIME_FIELDS if k in resource}
    collection = resource.get('collection')
    if isinstance(collection, dict):
        for key in ('collectedDateTime', 'collectedPeriod'):
            if key in collection:
                fields['collection.' + key] = collection[key]
    extensions = [e for e in resource.get('extension', []) if e.get('url') in TIME_EXTENSIONS]
    if extensions:
        fields['extension'] = extensions
    return fields


def resources(result):
    """Index identities from the authorised result, independently of answer citations."""
    if 'view' in result:
        return result['sources']
    body = result.get('fhir', {})
    records = ([e['resource'] for e in body.get('entry', []) if 'resource' in e]
               if body.get('resourceType') == 'Bundle' else [body])
    return [{'reference': r['resourceType'] + '/' + r['id'],
             'version': r.get('meta', {}).get('versionId'), 'sha256': fingerprint(r),
             'source_time': source_time(r)}
            for r in records if r.get('id') and r.get('resourceType') not in ('OperationOutcome', 'CapabilityStatement')]
