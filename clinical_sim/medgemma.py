"""Local MedGemma 2 connection and a patient-free protocol check."""
import json
from urllib.request import ProxyHandler, build_opener

from .agent import ChatModel, ModelConfig
from .fhir_access import NoRedirect
from .gemma_output import MODEL

BASE = 'http://127.0.0.1:8000/v1'


def config():
    return ModelConfig(base_url=BASE, model=MODEL, api_key='', token_parameter='max_tokens',
                       reasoning_effort='', api_style='chat_completions')


def check_identity(connection=None):
    connection = connection or config()
    with build_opener(ProxyHandler({}), NoRedirect).open(connection.base_url + '/models', timeout=5) as response:
        ids = [entry['id'] for entry in json.load(response)['data']]
    if connection.model not in ids:
        raise ValueError('Local server does not advertise ' + connection.model)


def check_reply(choice, expected, stage):
    """Diagnose only the patient-free fixture. Never print a full model payload."""
    msg = choice.get('message') or {}
    reason = choice.get('finish_reason')
    content = msg.get('content')
    text = content.strip() if isinstance(content, str) else ''
    if reason == 'length':
        problem = 'TRUNCATED'
    elif msg.get('tool_calls'):
        problem = 'EXTRA_CALL'
    elif reason != 'stop':
        problem = 'STOP_REASON'
    elif not text:
        problem = 'EMPTY'
    elif text == expected:
        return
    elif expected in text:
        problem = 'EXTRA_TEXT'
    else:
        problem = 'WRONG_VALUE'
    reasoning = bool(msg.get('reasoning') or msg.get('reasoning_content'))
    raise ValueError(f'{stage} {problem} finish={reason!a} reasoning_present={reasoning} '
                     f'expected={expected!a} received={text[:96]!a}')


def probe(*, tools=True, connection=None):
    connection = connection or config()
    check_identity(connection)
    client = ChatModel(connection)

    def complete(messages, **extra):
        payload = client.prepare(dict(model=client.config.model, messages=messages, temperature=0,
                                      max_tokens=512, **extra))
        result = client.complete(payload, timeout=180)
        if result.get('model') != connection.model or len(result['choices']) != 1:
            raise ValueError('Unexpected model or choice count')
        usage = result.get('usage') or {}
        details = usage.get('completion_tokens_details') or {}
        stage = 'lookup' if 'tools' in extra else 'after lookup' if tools else 'text'
        print(f"{stage}: output tokens={usage.get('completion_tokens', 'unreported')}, "
              f"reasoning tokens={details.get('reasoning_tokens', 'unreported')}", flush=True)
        return result['choices'][0]

    expected = 'violet-731'
    if tools:
        messages = [dict(role='user', content='Call lookup once with key demo. Copy the returned value exactly as your entire final reply. No explanation, quotes, punctuation around the value, or Markdown.')]
        schema = dict(name='lookup', description='Read a synthetic value', parameters=dict(
            type='object', properties={'key': {'type': 'string'}}, required=['key']))
        choice = complete(messages, tools=[dict(type='function', function=schema)], tool_choice='auto')
        calls = choice['message'].get('tool_calls') or []
        if choice['finish_reason'] != 'tool_calls' or len(calls) != 1:
            raise ValueError(f"LOOKUP CALL_FORMAT finish={choice['finish_reason']!a} calls={len(calls)}")
        call = calls[0]
        fn = call['function']
        if (not call['id'] or call['type'] != 'function' or fn['name'] != 'lookup'
                or json.loads(fn['arguments']) != {'key': 'demo'}):
            raise ValueError('LOOKUP CALL_ARGUMENTS expected lookup(key=demo)')
        messages.extend([dict(role='assistant', content=choice['message'].get('content'), tool_calls=calls),
                         dict(role='tool', tool_call_id=call['id'], content=expected)])
    else:
        messages = [dict(role='user', content='Reply with exactly ' + expected)]
    check_reply(complete(messages), expected, 'AFTER_LOOKUP' if tools else 'TEXT')
