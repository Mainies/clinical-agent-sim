"""Carry verified deliveries across turns of one host-validated conversation branch."""
import json

from .provenance import view_origin


def evidence_packet(branch, byte_limit):
    """Newest run first. Preserve whole rendered results and their query scope."""
    evidence, omitted, seen = [], 0, set()
    sources = {}
    remaining = byte_limit
    for run in branch:
        successful, delivered = {}, set()
        for event in run['events']:
            if event['kind'] == 'tool_result' and event['outcome'] == 'success':
                successful[event['action']] = event
            if event['kind'] == 'model_response':
                delivered.update(event['observation_actions'])
        for event in run['events']:
            if event['kind'] != 'observation' or event['withheld']:
                continue
            action = event['action']
            if action not in delivered or action not in successful or event['name'] == 'fhir_capabilities':
                continue
            result = successful[action]
            item = dict(source=event['event_id'], tool=event['name'], query=result['arguments'],
                        content=event['observation']['content'])
            links = result['result'].get('fhir', {}).get('link', [])
            page = result['result'].get('view')
            partial = page and (page['offset'] or page['next_offset'] is not None)
            if partial or any(link.get('relation') == 'next' for link in links):
                item['partial_page'] = True
            key = (item['tool'], json.dumps(item['query'], sort_keys=True), event['content_sha256'])
            if key in seen:
                continue
            seen.add(key)
            size = len(json.dumps(item, ensure_ascii=False).encode()) + 2
            if size > remaining:
                omitted += 1
                continue
            evidence.append(item)
            records = event.get('represented')
            if page and records:
                records = [dict(row, projection=view_origin(page)) for row in records]
            sources[item['source']] = records
            remaining -= size
    return evidence, omitted, sources
