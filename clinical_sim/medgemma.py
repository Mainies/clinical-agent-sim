"""Local MedGemma 2 connection and a patient-free protocol check."""
import json
from urllib.request import ProxyHandler, build_opener

from .agent import ChatModel, ModelConfig
from .fhir_access import NoRedirect

MODEL = 'google/medgemma-2-26B-A4B-it'
BASE = 'http://127.0.0.1:8000/v1'


def config():
    return ModelConfig(base_url=BASE, model=MODEL, api_key='', token_parameter='max_tokens',
                       reasoning_effort='', api_style='chat_completions')


def check_identity():
    with build_opener(ProxyHandler({}), NoRedirect).open(BASE + '/models', timeout=5) as response:
        ids = [entry['id'] for entry in json.load(response)['data']]
    if MODEL not in ids:
        raise ValueError('Local server does not advertise ' + MODEL)


def probe(*, tools=True):
    check_identity()
    client = ChatModel(config())

    def complete(messages, **extra):
        result = client.complete(dict(model=MODEL, messages=messages, temperature=0,
                                      max_tokens=512, **extra), timeout=180)
        if result.get('model') != MODEL or len(result['choices']) != 1:
            raise ValueError('Unexpected model or choice count')
        return result['choices'][0]

    expected = 'violet-731'
    if tools:
        messages = [dict(role='user', content='Call lookup once with key demo. Return only its value.')]
        schema = dict(name='lookup', description='Read a synthetic value', parameters=dict(
            type='object', properties={'key': {'type': 'string'}}, required=['key']))
        choice = complete(messages, tools=[dict(type='function', function=schema)], tool_choice='auto')
        calls = choice['message'].get('tool_calls') or []
        if choice['finish_reason'] != 'tool_calls' or len(calls) != 1:
            raise ValueError('Expected exactly one complete structured call')
        call = calls[0]
        fn = call['function']
        if (not call['id'] or call['type'] != 'function' or fn['name'] != 'lookup'
                or json.loads(fn['arguments']) != {'key': 'demo'}):
            raise ValueError('Invalid synthetic lookup')
        messages.extend([dict(role='assistant', content=choice['message'].get('content'), tool_calls=calls),
                         dict(role='tool', tool_call_id=call['id'], content=expected)])
    else:
        messages = [dict(role='user', content='Reply with exactly ' + expected)]
    final = complete(messages)
    if (final['finish_reason'] != 'stop' or final['message'].get('tool_calls')
            or (final['message'].get('content') or '').strip() != expected):
        raise ValueError('Incomplete or incorrect synthetic response')
