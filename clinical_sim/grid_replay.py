"""Rebuild completed Luna grid requests offline using recorded HTTP and provider replies."""
import argparse
from collections import deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .agent import ChatModel, ModelConfig, RunLog
from .context_grid import COHORT
from .graph_runner import ConsultationEngine
from .harness import Profile
from .snapshot import load_snapshot
from .trace_review import review_directory


def replay(directory):
    review_directory(directory)
    events = [json.loads(line) for line in (directory / 'trace.jsonl').read_text().splitlines()]
    workspace = events[0]
    start = next(e for e in events if e['kind'] == 'started')
    expected = events[-1]['result']
    if expected['status'] != 'completed' or start['model']['model'] != 'gpt-6-luna':
        raise ValueError('Replay requires a completed Luna grid trace')
    case = workspace['case_id']
    if case not in ('chart-126', 'chart-115'):
        raise ValueError('Unexpected grid case')
    chart, _ = load_snapshot(COHORT / case / 'bundle.json', 'http://127.0.0.1:8088/fhir',
                             workspace['bundle_sha256'])
    http = deque(item for e in events if e['kind'] == 'tool_result' for item in e['http'])
    calls = deque(e['payload'] for e in events if e['kind'] == 'model_request')
    replies = deque(e['response'] for e in events if e['kind'] == 'model_response')

    def read(url, timeout):
        item = http.popleft()
        if item['url'] != url:
            raise ValueError('FHIR request changed')
        return item['status'], item['body']

    def complete(payload, timeout):
        if calls.popleft() != payload:
            raise ValueError('Prepared provider request changed')
        return replies.popleft()

    chart.transport = read
    config = ModelConfig(api_key='offline-placeholder')
    model = ChatModel(config)
    model.complete = complete
    profile = Profile.load(directory / 'profile.json')
    with TemporaryDirectory() as root:
        replayed = []
        log = RunLog(root, replayed.append)
        result = ConsultationEngine(profile, transport='inprocess').run(
            chart, config, start['question'], log, model=model)
        review_directory(log.directory)
        def accounting(trace):
            return [(e['wire_bytes'], e['estimated_context'], e['accounting_basis'])
                    for e in trace if e['kind'] == 'model_request']

        if accounting(replayed) != accounting(events):
            raise ValueError('Context accounting changed')
        if (http or calls or replies or any(result.get(k) != expected.get(k)
                                           for k in ('status', 'stop_reason', 'answer', 'actions', 'model_calls'))):
            raise ValueError('Replay diverged from recorded consultation')
    return expected['model_calls']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('grid', type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in (args.grid / 'results.jsonl').read_text().splitlines()]
    completed = [row for row in rows if row['status'] == 'completed']
    calls = sum(replay(args.grid / row['run']) for row in completed)
    print(f'{len(completed)}/{len(rows)} runs completed. Reproduced {calls} requests offline.')


if __name__ == '__main__':
    main()
