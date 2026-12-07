"""Summarise paired chart access without assigning clinical grades."""
from collections import Counter, defaultdict

ARMS = ('baseline', 'shared')


def complete_sum(rows, key):
    values = [r[key] for r in rows]
    if values and all(v is not None for v in values):
        return sum(values)
    return None


def summarise(pairs, questions, references):
    groups = defaultdict(list)
    for pair in pairs:
        identity = pair['item']
        task = questions[identity]['task']
        inventory = references[identity]['inventory']
        groups[task, 'populated' if inventory else 'empty'].append(pair)

    results = []
    for (task, inventory), group in sorted(groups.items()):
        paired = [p for p in group if p['comparable']]
        arms = {}
        for arm in ARMS:
            attempted = [p['arms'][arm] for p in group if arm in p['arms']]
            rows = [p['arms'][arm] for p in paired]
            evidence = [r['evidence'] for r in rows]
            anchors = sum(e['anchors'] for e in evidence)
            texts = [e['distinct_text'] for e in evidence if e.get('distinct_text')]
            arms[arm] = dict(
                outcomes=dict(Counter(r['status'] for r in attempted)), unrun=len(group)-len(attempted),
                actions=complete_sum(rows, 'actions'), http=complete_sum(rows, 'http'),
                input_tokens=complete_sum(rows, 'input_tokens'), output_tokens=complete_sum(rows, 'output_tokens'),
                model_calls=complete_sum(rows, 'calls'), tool_errors=complete_sum(rows, 'tool_errors'),
                used_view=sum(r['view_attempts'] > 0 for r in rows),
                anchors=anchors, final=sum(e['final'] for e in evidence), cited=sum(e['cited'] for e in evidence),
                full_citations=sum(e['anchors'] > 0 and e['cited'] == e['anchors'] for e in evidence),
                full_inventory=sum(e['inventory'] > 0 and e['seen'] == e['inventory'] for e in evidence),
                empty_view=sum(e['empty_view_delivered'] for e in evidence),
                any_empty_search=sum(bool(e['empty_search_actions']) for e in evidence),
                target_texts=sum(t['targets'] for t in texts),
                final_texts=sum(t['in_answer_request'] for t in texts),
                other_texts=sum(t['other_texts_delivered'] for t in texts))
        results.append(dict(task=task, inventory=inventory, planned=len(group), paired=len(paired), arms=arms))
    return results


def markdown(results):
    lines = ['# Paired results by task', '',
             'Each row uses only matched, completed pairs. See strata.json for all outcomes, including unrun arms. '
             'View use counts consultations with at least one attempt. HTTP counts recorded gateway exchanges. '
             'Token totals sum requests, including repeated context. A dash means unavailable or no positive denominator.',
             '', '| Task | Inventory | Matched / planned | Arm | Used view | Actions | HTTP | Input tokens | '
             'Targets in final request | Targets cited | Items citing all targets |',
             '|---|---|---|---|---|---|---|---|---|---|---|']
    def ratio(n, d):
        return f'{n}/{d}' if d else '-'
    for group in results:
        n = group['paired']
        for arm, row in group['arms'].items():
            total = row['anchors']
            cells = [group['task'], group['inventory'], ratio(n, group['planned']), arm,
                     ratio(row['used_view'], n), row['actions'], row['http'], row['input_tokens'],
                     ratio(row['final'], total), ratio(row['cited'], total),
                     ratio(row['full_citations'], n) if total else '-']
            lines.append('| ' + ' | '.join('-' if v is None else str(v) for v in cells) + ' |')
    lines.extend(['', 'Targets are prespecified source records. Citations measure overlap, without checking the claim. '
                  'Review empty inventories separately for unsupported conclusions. '
                  'Related questions can share a patient. Treat each row as descriptive.', ''])
    for group in results:
        if any(r['target_texts'] for r in group['arms'].values()):
            lines.append('Distinct readable texts are counted within each question. A copy does not increase the count.')
            lines.append('')
            for arm, row in group['arms'].items():
                lines.append(f"- {arm.capitalize()} had {ratio(row['final_texts'], row['target_texts'])} target texts "
                             f"in the final request. Additional texts retrieved across questions numbered {row['other_texts']}.")
            lines.append('')
    return '\n'.join(lines)
