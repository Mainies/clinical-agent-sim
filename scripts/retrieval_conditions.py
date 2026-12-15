"""Shared action allowances and final coverage notices for the retrieval experiments."""
from dataclasses import replace
from itertools import permutations

from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile, SerialPolicy, UsageBudgetController
from clinical_sim.observation_search import coverage_key

ARMS = ('baseline', 'coverage', 'adaptive')
BASE, CAP = 8, 12
VERSION = 'coverage-v1'
SCHEDULE = [(i, arm) for i, order in enumerate(permutations(ARMS)) for arm in order]


class InitialBudgetProfile(Profile):
    """Keep the opening packet at eight actions. The gateway enforces the hard cap."""
    def messages(self, access, question):
        initial = replace(self, limits=replace(self.limits, actions=BASE))
        return Profile.messages(initial, access, question)


def ordered_suffix(pages):
    """Only make a chronology claim for a contiguous prefix with a strict time boundary."""
    seen = 0
    for page in pages:
        if (page['query'] != pages[0]['query'] or page['total'] != pages[0]['total']
                or page['order'] != 'asc' or page['offset'] != seen or page['time_uncertain_count']
                or not page['query'].get('start') or not page['query'].get('end')):
            raise ValueError('No comparable ascending prefix')
        seen += len(page['rows'])
    if not seen or pages[-1]['next_offset'] != seen or pages[-1]['tie_after']:
        raise ValueError('No strict boundary to unseen records')
    return (f' Visible rows 1–{seen} are in ascending event-time order. '
            'Every unseen matching row occurs strictly later than the last visible row.')


class SearchProgress:
    """Retain only scoped identifiers and page metadata, never the answer key."""
    def __init__(self):
        self.pages = {}
        self.masked = set()

    def observe(self, event):
        if event['kind'] == 'observation':
            self.masked.update(event['masked_actions'])
            if event['withheld']:
                self.masked.add(event['action'])
        if (event['kind'] == 'tool_result' and event['name'] == 'observation_search'
                and event['outcome'] == 'success'):
            view = event['result']['view']
            self.pages[event['action']] = (
                coverage_key(view['query']), view['total'], {r['ref'] for r in view['rows']},
                view['next_offset'] is not None)

    def extend(self):
        if BASE not in self.pages or BASE in self.masked:
            return False
        key, total, refs, more = self.pages[BASE]
        prior = set().union(*(p[2] for n, p in self.pages.items() if n < BASE and p[0] == key))
        return more and bool(refs - prior) and len(prior | refs) < total

    def notice(self):
        groups = {}
        for number, (key, total, refs, _) in self.pages.items():
            first, expected, visible = groups.setdefault(key, (number, total, set()))
            if expected != total:
                raise ValueError('Search total changed inside one snapshot')
            if number not in self.masked:
                visible.update(refs)
        return ' '.join(f'Observation search begun at action {first}: {len(refs)} of {total} '
                        f'matching rows in the current context, {total-len(refs)} unseen.'
                        for first, total, refs in groups.values())


class TrialPolicy(SerialPolicy):
    """Inject only a measured coverage statement or a grant of additional actions."""
    def __init__(self, arm, progress):
        self.arm, self.progress = arm, progress
        self.version = VERSION + '-' + arm

    async def decide(self, messages, tools, complete, final):
        if self.arm == 'coverage' and final:
            notice = self.progress.notice()
            if notice:
                messages[-1]['content'] += '\n' + notice
        if self.arm == 'adaptive' and not final and self.progress.extend():
            used = sum(m['role'] == 'tool' for m in messages)
            messages.append(dict(role='user', content=(
                f'The retrieval allowance has been extended to {CAP} actions in total. '
                f'{CAP-used} actions remain.')))
        return await complete(messages)


def condition(profile, arm, progress):
    if arm not in ARMS or profile.limits.actions != BASE:
        raise ValueError('Unexpected condition or starting budget')
    if arm == 'baseline':
        return ConsultationEngine(profile)
    policy = TrialPolicy(arm, progress)
    if arm == 'coverage':
        return ConsultationEngine(profile, policy=policy)

    class ConditionalBudget(UsageBudgetController):
        def after_observation(self, messages, tools, final_prompt, actions, strategy):
            reason = super().after_observation(messages, tools, final_prompt, actions, strategy)
            if reason is None and actions >= BASE and not progress.extend():
                return 'action_limit'
            return reason

    adaptive = replace(profile, limits=replace(profile.limits, actions=CAP))
    return ConsultationEngine(adaptive, policy=policy, budget=ConditionalBudget)
