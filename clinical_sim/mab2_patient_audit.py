"""Read-only patient-reference diagnostics from visible, recorded exchanges."""
import ast
import json


def bundle_summary(text):
    # Historical tool messages are str(dict). Never evaluate executable code.
    if not isinstance(text, str) or len(text) > 2_000_000:
        return None
    try:
        try:
            bundle = json.loads(text)
        except ValueError:
            bundle = ast.literal_eval(text)
        if not isinstance(bundle, dict) or bundle.get('resourceType') != 'Bundle':
            return None
        ids = [r['id'] for item in bundle.get('entry', [])
               if (r := item.get('resource', {})).get('resourceType') == 'Patient'
               and isinstance(r.get('id'), str)]
        return dict(total=bundle.get('total'), ids=ids,
                    more=any(link.get('relation') == 'next' for link in bundle.get('link', [])))
    except (ValueError, SyntaxError, TypeError, AttributeError, RecursionError):
        return None


def references(value):
    if isinstance(value, list):
        for item in value:
            yield from references(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in ('patient', 'subject', 'patient_id'):
                ref = item.get('reference') if isinstance(item, dict) else item
                if isinstance(ref, str) and ref.strip():
                    yield ref
            else:
                yield from references(item)


def annotate(turns):
    """Compare proposed references with prior visible results, never the private grader."""
    seen = set()
    previous = None
    flags = set()
    lookups = 0
    for turn in turns:
        for call in turn['calls']:
            events = call['patient'] = []

            def record(label, value, flag=False):
                events.append(dict(label=label, value=value))
                if flag:
                    flags.add(label)

            if call['name'] in ('patient_search', 'fhir_patient_search'):
                record('Lookup proposed', lookups + 1)
                lookups += 1
                if not call['returned']:
                    continue
                summary = bundle_summary(call['output'])
                if summary is None:
                    record('Unparsed patient reply', None, True)
                    continue
                ids, total = summary['ids'], summary['total']
                record('Patient IDs on returned page', ids)
                record('Reported total', total)
                if total == 0:
                    record('Empty lookup', True, True)
                elif len(ids) > 1 or (isinstance(total, int) and total > 1) or summary['more']:
                    record('Multiple matches or more pages', True, True)
                elif not ids:
                    record('No readable patient ID', True, True)
                seen.update(ids)
                continue
            try:
                args = json.loads(call['arguments'])
            except (ValueError, TypeError):
                continue
            for ref in references(args):
                identifier = ref.strip().rstrip('/').split('/')[-1]
                if previous is not None and previous != identifier:
                    record('Proposed patient changed', ref, True)
                previous = identifier
                if not seen:
                    record('No earlier returned ID to compare', ref)
                elif identifier in seen:
                    record('Matches an earlier returned ID', ref)
                else:
                    record('Outside earlier returned IDs', ref, True)
    if lookups > 1:
        flags.add('Repeated patient lookup')
    return sorted(flags)
