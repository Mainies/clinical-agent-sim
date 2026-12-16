"""Build the same tools-off histories for both models from synthetic MCP reads."""
from copy import deepcopy
import json
import random
import time

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.evidence import fingerprint
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.graph_runner import ConsultationEngine, FINAL
from clinical_sim.trace_review import review_directory
from scripts.gb10_retrieval_trial import MAX_NEW_TOKENS, notice_for, retrieval_profile
from scripts.study1_retrieval import CASES, QUESTION, PageReader, scenario, tool

VISIBLE = (10, 21, 21, 41, 80, 80)
PARTIAL = (0, 4, 5)


class ScriptedSearch:
    """Force the final synthesis step without injecting a scripted answer."""
    def __init__(self):
        self.reader = PageReader(False, 10)
        self.calls = 0

    def complete(self, payload, timeout):
        if not payload.get('tools'):
            return {'choices': [{'message': {'content': 'End of scripted capture.'}}]}
        reply = self.reader.complete(payload, timeout)
        if not reply['choices'][0]['message'].get('tool_calls'):
            reply = tool('finish_retrieval')
        self.calls += 1
        reply['choices'][0]['message']['tool_calls'][0]['id'] = f'call_{self.calls}'
        return reply


def capture(folder, chart, server):
    records, _, target = scenario(f'grid{chart}', *CASES[chart])
    access = FhirAccess({'entry': [{'resource': r} for r in records]}, server.base)
    log = RunLog(folder)
    config = ModelConfig(model='scripted-search', base_url='http://127.0.0.1', api_style='chat_completions',
                         token_parameter='max_tokens', reasoning_effort='')
    result = ConsultationEngine(retrieval_profile()).run(access, config, QUESTION, log, ScriptedSearch())
    if result['status'] != 'completed':
        raise RuntimeError(f"Scripted retrieval failed at {log.directory}: {result.get('error')}")
    audit = review_directory(log.directory)
    events = [json.loads(line) for line in (log.directory/'trace.jsonl').read_text().splitlines()]
    final, = [e for e in events if e['kind'] == 'model_request' and e['final']]
    visible = [e for e in events if e['kind'] == 'tool_result' and e['action'] in final['observation_actions']]
    opened = [e['result']['fhir']['id'] for e in visible if e['name'] == 'fhir_read']
    total, _ = CASES[chart]
    count = VISIBLE[chart]
    notice = notice_for(events)
    ordered = notice_for(events, ordered=True)
    expected = (f'Observation search begun at action 1: {count} of {total} matching rows '
                f'in the current context, {total-count} unseen.')
    if (audit['status'] != 'completed' or 'tools' in final['payload'] or final['payload']['messages'][-1] != FINAL
            or notice != expected or (ordered != notice) != (chart in PARTIAL)
            or len(visible) != len(audit['actions']) or opened != ([target] if chart in (0, 1, 3) else [])):
        raise ValueError(f'Unexpected captured evidence on chart {chart}')
    return dict(trace=log.id, messages=final['payload']['messages'], coverage=notice, ordered=ordered)


def schedule(charts, repeats):
    """Keep matched pairs adjacent and counterbalance the order of each contrast."""
    jobs = []
    for number, arms in enumerate((('baseline', 'coverage'), ('coverage', 'ordered'))):
        rng = random.Random(17012 + number)
        blocks = []
        for chart in charts:
            if number and chart not in PARTIAL:
                continue
            orders = [arms, arms[::-1]] * (repeats // 2) + [arms] * (repeats % 2)
            rng.shuffle(orders)
            blocks.extend((chart, rep, order) for rep, order in enumerate(orders))
        rng.shuffle(blocks)
        for chart, rep, order in blocks:
            for arm in order:
                jobs.append(dict(chart=chart, contrast=number, repeat=rep, arm=arm))
    return jobs


def request(model, source, arm, *, max_new_tokens=MAX_NEW_TOKENS):
    messages = deepcopy(source['messages'])
    if arm != 'baseline':
        messages[-1]['content'] += '\n' + source[arm]
    profile = retrieval_profile(max_new_tokens=max_new_tokens)
    return model.prepare(dict(model=model.config.model, messages=messages, max_tokens=profile.limits.final_output))


def complete(model, payload):
    start = time.monotonic()
    response = model.complete(payload, timeout=180)
    duration = round(time.monotonic() - start, 3)
    return dict(request_sha256=fingerprint(payload), elapsed_seconds=duration, response=response)


def status(response):
    choices = response.get('choices')
    if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
        choice = choices[0]
        if choice.get('finish_reason') == 'length':
            return 'budget_exhausted'
        message = choice.get('message')
        if (choice.get('finish_reason') == 'stop' and isinstance(message, dict)
                and not message.get('tool_calls') and not message.get('refusal')
                and isinstance(message.get('content'), str) and message['content'].strip()):
            return 'completed'
    return 'invalid_model_response'
