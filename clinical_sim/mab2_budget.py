"""Matched development budgets and a synthetic tool-history compatibility check."""
from copy import deepcopy
from statistics import median

# Keep the stripped prompt, sampling, interface and task set fixed.
BUDGETS = (
    ('ref64', 65536, 4096, False),
    ('off4', 131072, 4096, False),
    ('off32', 131072, 32768, False),
    ('think32', 131072, 32768, True),
    ('think16', 131072, 16384, True),
    ('think8', 131072, 8192, True),
    ('think4', 131072, 4096, True),
    ('think2', 131072, 2048, True),
)
CONTRASTS = {
    'context_4k': ('ref64', 'off4'),
    'output_off': ('off4', 'off32'),
    'thinking_32k': ('off32', 'think32'),
    'thinking_4k': ('off4', 'think4'),
    **{f'output_on_{a}_to_{b}': (f'think{a}', f'think{b}')
       for a,b in ((32,16),(16,8),(8,4),(4,2))},
}


def reasoning(message):
    for field in ('reasoning', 'reasoning_content'):
        value = message.get(field)
        if isinstance(value, str) and value.strip():
            return value
    return None


def continuation(model, message):
    """Only the live episode receives prior tool-turn reasoning."""
    calls = message.get('tool_calls') or []
    result = dict(role='assistant', content=None, tool_calls=calls)
    if model.thinking and calls and (value := reasoning(message)):
        result[model.history_field] = value
    return result


def verify_history(model, messages, schemas):
    """Detect fields silently ignored by the chat template using actual prompt usage.

    Compare two fixed synthetic calculator histories. Only the length of the
    marker in the assistant field changes. No clinical data or answer keys.
    """
    def count(field, repetitions):
        probe = deepcopy(messages)
        assistant = probe[-2]
        for key in ('reasoning', 'reasoning_content'):
            assistant.pop(key, None)
        if field:
            assistant[field] = 'synthetic marker ' * repetitions
        payload = model.payload(probe, schemas)
        payload['max_tokens'] = 1
        reply = model.request('/chat/completions', payload)
        n = (reply.get('usage') or {}).get('prompt_tokens')
        if type(n) is not int:
            raise RuntimeError('Cannot verify history without server prompt token counts')
        return n

    for field in ('reasoning', 'reasoning_content'):
        try:
            short, long = count(field, 1), count(field, 64)
        except RuntimeError as exc:
            if 'HTTP 400' in str(exc) or 'HTTP 422' in str(exc):
                continue
            raise
        if long > short + 32:
            model.history_field = field
            return
    raise RuntimeError('The served template did not retain either reasoning field in a synthetic '
                       'tool continuation. Thinking trials stopped. Check vLLM and the checkpoint template.')


def metrics(rows):
    """Aggregate observed usage. Missing token counts never become zero."""
    records = []
    for row in rows:
        turns = row['usage']
        tokens = [t.get('tokens') or {} for t in turns]
        output = [t.get('completion_tokens') for t in tokens]
        peak = [t.get('prompt_tokens') for t in tokens]
        records.append(dict(
            generated=sum(output) if output and None not in output else None,
            peak=max(peak) if peak and None not in peak else None,
            seconds=round(sum(t['seconds'] for t in turns), 2) if turns and all('seconds' in t for t in turns) else None,
            length=any(t.get('stop')=='length' for t in turns),
            reasoning=any(t.get('reasoning_present') for t in turns),
        ))
    result = dict(episodes=len(records), length_stops=sum(r['length'] for r in records),
                  with_reasoning=sum(r['reasoning'] for r in records))
    for key in ('generated','seconds','peak'):
        values = [r[key] for r in records if r[key] is not None]
        result[key] = dict(known=len(values), median=median(values) if values else None,
                           maximum=max(values) if values else None)
    return result
