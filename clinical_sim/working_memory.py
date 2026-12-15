"""Question-local reuse of validated reads. No model, persistent store or extra authority."""
from dataclasses import dataclass

from .evidence import fingerprint, resources


@dataclass(frozen=True)
class Page:
    action: int
    result: dict
    root: int
    references: frozenset
    header: str


class WorkingMemory:
    """Instantiate once per pinned consultation. Exact repeats still cost an action."""

    def __init__(self):
        self.pages = {}
        self.parents = {}
        self.headers = {}

    def lookup(self, name, arguments):
        return self.pages.get(fingerprint([name, arguments]))

    def remember(self, action, name, arguments, result):
        prior = self.lookup(name, arguments)
        if prior:
            header = f'Recall of action {prior.action}. {prior.header}'
        else:
            body = result.get('fhir', {})
            parent = self.parents.get(arguments.get('url')) if isinstance(arguments, dict) else None
            root = parent.root if parent else action
            refs = frozenset(row['reference'] for row in resources(result))
            cumulative = refs | (parent.references if parent else frozenset())
            links = [link['url'] for link in body.get('link', []) if link.get('relation') == 'next']
            header = f'Action {action}. Query {root}: {len(cumulative)} distinct records fetched through this page.'
            if body.get('resourceType') == 'Bundle':
                header += ' More pages available.' if links else ' No next link on this page.'
            if 'view' in result:
                view = result['view']
                order = '' if 'query' in view else ', in reference order'
                header = f"Action {action}. {len(view['rows'])} of {view['total']} rows on this page{order}."
                if view['name'] == 'observation_search':
                    if view['time_uncertain_count']:
                        header += ' Some coded records lack a comparable instant. Time bounds exclude those rows.'
                    if view['status_uncertain_count']:
                        header += ' Status is uncertain for some coded records.'
                    if view['tie_before'] or view['tie_after']:
                        header += ' Equal event times span pages.'
            page = Page(action, result, root, cumulative, header)
            self.pages[fingerprint([name, arguments])] = page
            for link in links:
                self.parents[link] = page
        self.headers[action] = header
        return header

    def placeholder(self, action):
        return self.headers[action] + ' Content masked. Repeat the exact call to recall.'

    def fit(self, messages, actions, decide):
        """Try oldest successful outputs first. Roll back if the new page still cannot fit."""
        original = decide(messages)
        if original not in ('context_limit', 'observation_withheld'):
            return messages, original, []
        trial = list(messages)
        removed = []
        number = 0
        best = (messages, original, [])
        for i, message in enumerate(messages):
            if message['role'] != 'tool':
                continue
            number += 1
            if number >= actions or number not in self.headers:
                continue
            replacement = self.placeholder(number)
            if len(replacement.encode()) >= len(message['content'].encode()):
                continue
            trial[i] = dict(message, content=replacement)
            removed.append(number)
            reason = decide(trial)
            if reason is None:
                return trial, reason, removed
            if reason in ('context_limit', 'action_limit') and best[1] == 'observation_withheld':
                best = (list(trial), reason, list(removed))
                if reason == 'action_limit':
                    break
        return best
