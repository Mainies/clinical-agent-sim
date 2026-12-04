"""Gemma 4 wire framing for the GB10 vLLM endpoint."""
import hashlib
import re

from .fhir_access import InfrastructureError

MODEL = 'google/medgemma-2-26B-A4B-it'


def request_options():
    # Keep delimiters visible to the parser even when generation of thoughts is off.
    return dict(chat_template_kwargs={'enable_thinking': False}, skip_special_tokens=False)


def final_text(text):
    """Accept plain answers or the answer following a complete Gemma channel."""
    body = text.lstrip()
    if body.startswith('<|channel>thought'):
        _, closed, body = body.partition('<channel|>')
        if not closed:
            raise InfrastructureError('UNCLOSED_CHANNEL: no final-answer boundary. '
                                      'Reload the updated GB10 server with bash scripts/gb10.sh serve.')
    elif body.startswith(('thought\n', 'thought\r\n')):
        # Gemma sometimes emits a bare role label with thinking disabled.
        body = body.split('\n', 1)[1]
    if '<|channel>' in body or '<channel|>' in body:
        raise InfrastructureError('Unexpected Gemma channel boundary in answer')
    return re.sub(r'(?:(?:<turn\|>|<eos>)\s*)+$', '', body).strip()


def parse_response(result, raw):
    """Keep usage, stop reasons and native tool calls intact. Never replay thought fields."""
    for choice in result.get('choices', []):
        msg = choice.get('message') or {}
        msg.pop('reasoning', None)
        msg.pop('reasoning_content', None)
        if isinstance(msg.get('content'), str):
            msg['content'] = final_text(msg['content'])
    result['gemma_parser'] = dict(version=1, wire_sha256=hashlib.sha256(raw).hexdigest())
    return result
