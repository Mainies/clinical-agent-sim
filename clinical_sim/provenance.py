"""Observable chart access for a consultation. No clinical judgements or model calls."""
from collections import Counter, defaultdict
import re

from .evidence import digest

CITATION = re.compile(r'\[([A-Z][A-Za-z]+/[A-Za-z0-9.-]+(?:/_history/[A-Za-z0-9.-]+)?)\]')


def record_ids(index):
    """Keep the version and content fingerprint together, even for unversioned records."""
    return [{k: row[k] for k in ('reference', 'version', 'sha256')} for row in index]


def contains_opening(payload, checksum):
    """Prior dialogue alone cannot establish evidence. Match the host's exact user packet."""
    return any(isinstance(item, dict) and item.get('role') == 'user'
               and isinstance(item.get('content'), str) and digest(item['content']) == checksum
               for item in payload.get('messages', payload.get('input', [])))


def view_origin(page):
    return 'directory_only' if page['name'] in ('documentation', 'recent_documents') else 'view_only'


class EvidenceLedger:
    """Fold v3 events into the same reviewable facts online and offline."""

    def __init__(self):
        self.versions = defaultdict(set)
        self.delivered = defaultdict(dict)
        self.observations = {}
        self.opening = {}
        self.opening_hash = None
        self.opening_call = None
        self.issues = Counter()
        self.pages = set()
        self.stage = 'setup'
        self.active = False
        self.opaque = False
        self.context_receipts = False
        self.track_context = False
        self.has_projections = False
        self.recalled = 0
        self.view_pages = {}
        self.view_totals = {}
        self.view_refs = defaultdict(set)
        self.uncertain_searches = set()
        self.last_origins = {}

    def see(self, origin, records):
        if records is None:
            self.opaque = True
            return
        for row in records:
            ref, version = row['reference'], row['version']
            self.versions[ref].add(version)
            exposure = row.get('projection', origin)
            # Prefer a full source over a directory entry in the same exchange.
            key = (ref, version)
            partial = ('directory_only', 'view_only')
            self.has_projections |= exposure in partial
            if self.last_origins.get(key) in (None, *partial):
                self.last_origins[key] = exposure
            if self.delivered[ref].get(version) in (None, *partial):
                self.delivered[ref][version] = exposure

    def observe(self, event):
        kind = event['kind']
        if kind == 'workspace_context':
            self.opening = event.get('carried_sources', {})
            if event.get('carried_partial_pages'):
                self.issues['carried_partial_pages'] = event['carried_partial_pages']
            if event.get('omitted_results'):
                self.issues['history_omitted'] = event['omitted_results']
        elif kind == 'started' and 'snapshot_versions' in event:
            self.active = True
            self.context_receipts = bool(event.get('context_receipts'))
            self.track_context = 'memory' in event.get('profile', {})
            for ref, version in event['snapshot_versions'].items():
                self.versions[ref].add(version)
            self.initial = event['initial_records']
            self.opening_hash = event['opening_sha256']
            self.stage = 'gateway_setup'
        elif not self.active:
            return
        elif kind == 'graph_node':
            self.stage = event['node']
        elif kind == 'tool_attempt':
            self.stage = 'chart_access'
        elif kind == 'tool_failure':
            self.issues['tool_failure'] += 1
        elif kind == 'tool_result':
            self.stage = 'rendering'
            if event['outcome'] != 'success':
                self.issues[event['outcome']] += 1
                return
            for row in event['resources']:
                self.versions[row['reference']].add(row['version'])
            if 'view' in event['result']:
                self.view_pages[event['action']] = event['result']['view']
            if event.get('recalled_from'):
                self.recalled += 1
                return
            body = event['result'].get('fhir', {})
            if event.get('http'):
                self.pages.discard(event['http'][-1].get('url'))
            self.pages.update(link['url'] for link in body.get('link', []) if link.get('relation') == 'next')
            if any(issue.get('severity') == 'warning' for entry in body.get('entry', [])
                   for issue in entry.get('resource', {}).get('issue', [])):
                self.issues['search_warning'] += 1
        elif kind == 'observation':
            if event.get('masked_actions'):
                self.issues['masked'] += len(event['masked_actions'])
            self.observations[event['action']] = event['represented']
            if event['withheld']:
                self.issues['withheld'] += 1
        elif kind == 'model_request':
            self.stage = 'provider'
            if contains_opening(event['payload'], self.opening_hash):
                self.opening_call = event['call']
        elif kind == 'model_response':
            self.stage = 'response'
            self.last_origins.clear()
            if self.opening_call == event['call']:
                self.see('initial', self.initial)
                for records in self.opening.values():
                    self.see('carried', records)
            for number in event['observation_actions']:
                page = self.view_pages.get(number)
                records = self.observations[number]
                if page is not None:
                    query = page.get('query')
                    if page['name'] == 'observation_search':
                        from .observation_search import coverage_key
                        if ((page['time_uncertain_count'] and ('start' in query or 'end' in query)) or
                                (page['status_uncertain_count'] and query.get('status') not in (None, 'unknown'))):
                            self.uncertain_searches.add(coverage_key(query))
                        query = coverage_key(query)
                    scope = page['name'] + ('/' + query if query else '')
                    if page.get('order_ref'):
                        scope = page['name'] + '[' + page['order_ref'] + ']/' + page['query']
                    self.view_totals[scope] = page['total']
                    # A medication preview cites a second source but delivers only one index row.
                    visible = {r['reference'] for r in records or []}
                    self.view_refs[scope].update(r['ref'] for r in page['rows'] if r['ref'] in visible)
                self.see(view_origin(page) if page is not None else 'retrieved', records)
        elif kind == 'policy_decision':
            self.stage = 'decision'

    def citation(self, citation):
        ref, _, version = citation.partition('/_history/')
        if ref not in self.versions:
            return 'unresolved'
        seen = self.delivered.get(ref, {})
        if version:
            if version in seen:
                return seen[version]
            known = self.versions[ref] - {None}
            if version not in known:
                return 'wrong_version' if known else 'unknown'
        elif seen:
            return next(iter(seen.values()))
        return 'unknown' if self.opaque else 'chart_only'

    def summary(self, result):
        issues = dict(self.issues)
        if self.pages:
            issues['unread_pages'] = len(self.pages)
        incomplete = sum(len(self.view_refs[name]) < total for name, total in self.view_totals.items())
        if incomplete:
            issues['partial_views'] = incomplete
        if self.uncertain_searches:
            issues['uncertain_searches'] = len(self.uncertain_searches)
        if self.opaque:
            issues['unknown_projection'] = 1
        if result.get('stop_reason') in ('context_limit', 'action_limit'):
            issues[result['stop_reason']] = 1
        notes = {
            'uncertain_searches': 'Observation filters excluded records with uncertain timing or status. Check the unfiltered history.',
            'partial_views': 'Some rows in a requested clinical view did not reach the assistant.',
            'masked': 'Earlier results were removed from active context to make room. Check the original sources.',
            'carried_partial_pages': 'An earlier result was one page of a longer search. Check coverage before inferring absence.',
            'history_omitted': 'Some earlier search results did not fit in the follow-up context.',
            'withheld': 'A chart result exceeded the context limit and was withheld.',
            'input_error': 'The assistant made an invalid chart request.',
            'http_error': 'The chart server rejected a request.',
            'tool_failure': 'A chart read failed.',
            'search_warning': 'The chart server reported a search warning.',
            'unread_pages': 'At least one search had another page that was not opened.',
            'unknown_projection': 'The displayed source coverage could not be verified.',
            'context_limit': 'The context limit ended chart retrieval.',
            'action_limit': 'The chart lookup limit was reached.',
        }
        citations = {ref: self.citation(ref) for ref in CITATION.findall(result.get('answer') or '')}
        context = {}
        if self.track_context:
            refs = {ref for ref, _ in self.last_origins}
            visible = {}
            for key in citations:
                base, _, version = key.partition('/_history/')
                visible[key] = (base, version) in self.last_origins if version else base in refs
            context = dict(recalled_actions=self.recalled, last_request_records=len(refs),
                           citations_in_last_request=sum(visible.values()))
            if self.context_receipts:
                for key, origin in citations.items():
                    if origin in ('initial', 'retrieved', 'carried', 'view_only', 'directory_only'):
                        if not visible[key]:
                            citations[key] = 'earlier_only'
                        elif self.has_projections:
                            ref, _, version = key.partition('/_history/')
                            matches = [value for (name, v), value in self.last_origins.items()
                                       if name == ref and (not version or v == version)]
                            citations[key] = matches[0] if len(matches) == 1 else 'unknown'
        if self.view_totals:
            context['views'] = {name: dict(delivered=len(self.view_refs[name]), total=total)
                                for name, total in self.view_totals.items()}
        return dict(citations=citations, limitations=[notes[k] for k in issues],
                    audit=dict(**context, stage='completed' if result['status'] == 'completed' else self.stage,
                               issues=issues, delivered_records=len(self.delivered),
                               citation_counts=dict(Counter(citations.values()))))
