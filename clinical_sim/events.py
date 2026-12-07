"""Versioned local consultation events. Clinical clocks remain in the source records."""
from collections import defaultdict
import copy
import json
from pathlib import Path
import time
import uuid

from .evidence import digest
from .provenance import EvidenceLedger

VERSION = 3
ACTORS = {
    'workspace_context': 'host', 'started': 'harness', 'mcp_connected': 'gateway',
    'graph_node': 'harness', 'context_growth': 'harness', 'model_request': 'harness',
    'model_response': 'provider', 'model_failure': 'harness', 'policy_decision': 'policy',
    'tool_attempt': 'harness', 'tool_result': 'gateway', 'tool_failure': 'harness',
    'context_response_withheld': 'harness', 'observation': 'harness',
    'retrieval_stopped': 'harness', 'finished': 'harness',
}


def outputs(payload):
    """Inspect the prepared wire body for the two supported provider formats."""
    for item in payload.get('messages', []):
        if item.get('role') == 'tool':
            yield item['tool_call_id'], item['content']
    for item in payload.get('input', []):
        if isinstance(item, dict) and item.get('type') == 'function_call_output':
            yield item['call_id'], item['output']


def matched_actions(payload, observations):
    # Provider call IDs can repeat. Match both ID and exact text, preserving
    # multiplicity. Never guess which duplicate a custom policy dropped.
    present = defaultdict(int)
    for identity, content in outputs(payload):
        present[identity, digest(content)] += 1
    candidates = defaultdict(list)
    for action, key in observations.items():
        candidates[key].append(action)
    return sorted(action for key, actions in candidates.items()
                  if present[key] == len(actions) for action in actions)


class RunLog:
    """Single writer per serial consultation. Existing v1 files remain untouched."""
    def __init__(self, root, notify=lambda event: None):
        self.id = str(uuid.uuid4())
        self.directory = Path(root) / self.id
        self.directory.mkdir(parents=True, mode=0o700)
        self.notify = notify
        self.origin = time.monotonic_ns()
        self.sequence = self.calls = self.actions = 0
        self.closed = False
        self.ledger = EvidenceLedger()

    def emit(self, kind, **data):
        if self.closed:
            raise RuntimeError('Run already finished')
        sequence = self.sequence + 1
        event = dict(trace_version=VERSION, run_id=self.id, sequence=sequence,
                     event_id=f'{self.id}/{sequence}', actor=ACTORS[kind], kind=kind,
                     time=time.time(), elapsed_ns=time.monotonic_ns()-self.origin)
        if event.keys() & data.keys():
            raise ValueError('Reserved event field')
        event.update(copy.deepcopy(data))
        line = json.dumps(event, ensure_ascii=False, allow_nan=False)
        with (self.directory/'trace.jsonl').open('a', encoding='utf-8') as output:
            output.write(line + '\n')
        self.sequence = sequence
        self.calls += int(kind == 'model_request')
        self.actions += int(kind == 'tool_attempt')
        self.closed = kind == 'finished'
        self.ledger.observe(event)
        self.notify(event)

    def finish(self, **result):
        if self.closed:
            raise RuntimeError('Run already finished')
        result = dict(result, run_id=self.id)
        if result.get('mode') == 'agent':
            if self.ledger.active:
                result.update(self.ledger.summary(result))
            result.update(actions=self.actions, model_calls=self.calls)
            result.setdefault('elapsed_seconds', round((time.monotonic_ns()-self.origin)/1e9, 3))
        path = self.directory/'result.json'
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
        temp.replace(path)
        self.emit('finished', result=result)
        return result
