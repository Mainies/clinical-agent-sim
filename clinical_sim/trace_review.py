"""Check one v2 agent trace offline and print a summary without clinical content."""
import argparse
import json
from pathlib import Path

from .events import ACTORS, VERSION, matched_actions
from .evidence import digest, fingerprint, resources


class TraceError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise TraceError(reason)


def review(events):
    """Reconstruct attempts and exact observation inclusion from the recorded wire bodies."""
    run = end = pending_call = pending_action = None
    elapsed = -1
    actions, observations, requests = {}, {}, {}
    started = False
    limit = None
    stopped = None
    for index, event in enumerate(events, 1):
        require(end is None, 'Event after terminal result')
        require(event.get('trace_version') == VERSION, 'Requires a v2 trace')
        run = run or event['run_id']
        kind = event['kind']
        require(event['run_id'] == run and event['sequence'] == index and
                event['event_id'] == f'{run}/{index}', 'Missing, reordered or mixed events')
        require(kind in ACTORS and event['actor'] == ACTORS[kind], 'Invalid event actor or kind')
        require(event['elapsed_ns'] >= elapsed, 'Execution clock moved backwards')
        elapsed = event['elapsed_ns']
        if kind == 'started':
            require(not started and event['mode'] == 'agent', 'Expected one agent consultation')
            started = True
            limit = event['budgets']['actions']
        elif kind == 'finished':
            end = event['result']
        elif kind != 'workspace_context':
            require(started, 'Operation before run start')
        if kind == 'retrieval_stopped':
            require(stopped is None and event['actions'] == len(actions), 'Invalid retrieval boundary')
            stopped = event['reason']
        if kind == 'tool_attempt':
            number = event['action']
            require(stopped is None and number <= limit and event['remaining_actions'] == limit-number,
                    'Action outside retrieval budget')
            require(number == len(actions)+1 and pending_action is None and pending_call is None,
                    'Unexpected serial action')
            pending_action = number
            actions[number] = dict(turn=event['turn'], tool_call_id=event['tool_call_id'], name=event['name'],
                                   outcome='pending', resources=0, observation='none', acknowledged_calls=[])
        elif kind in ('tool_result','tool_failure','observation'):
            number = event['action']
            require(number == pending_action, 'Unmatched tool event')
            action = actions[number]
            require(all(event[k] == action[k] for k in ('turn','tool_call_id','name')), 'Tool correlation mismatch')
            if kind == 'observation':
                require(action['outcome'] != 'pending', 'Observation without result')
                message = event['observation']
                checksum = digest(message['content'])
                require(message['tool_call_id'] == action['tool_call_id'] and checksum == event['content_sha256']
                        and len(message['content'].encode()) == event['content_bytes'], 'Observation mismatch')
                observations[number] = (message['tool_call_id'], checksum)
                action['observation'] = 'limitation' if event['withheld'] else 'prepared'
                pending_action = None
            elif kind == 'tool_failure':
                require(action['outcome'] == 'pending', 'Duplicate tool outcome')
                action['outcome'] = 'failed'
                pending_action = None
            else:
                require(action['outcome'] == 'pending', 'Duplicate tool outcome')
                require(resources(event['result']) == event['resources'], 'Resource fingerprint mismatch')
                action.update(outcome=event['outcome'], resources=len(event['resources']))
        elif kind == 'model_request':
            number = event['call']
            require(number == len(requests)+1 and pending_call is None and pending_action is None,
                    'Unexpected serial model call')
            require(event['final'] == (stopped is not None), 'Wrong provider phase')
            if event['final']:
                require(not event['payload'].get('tools'), 'Final request advertised tools')
            require(fingerprint(event['payload']) == event['payload_sha256'], 'Provider payload mismatch')
            included = matched_actions(event['payload'], observations)
            require(included == event['observation_actions'], 'Observation attribution mismatch')
            pending_call = number
            requests[number] = (event['turn'], event['final'], included)
        elif kind in ('model_response','model_failure'):
            require(event['call'] == pending_call, 'Unmatched provider event')
            turn, final, included = requests[pending_call]
            require((event['turn'],event['final']) == (turn,final), 'Provider correlation mismatch')
            if kind == 'model_response':
                require(included == event['observation_actions'], 'Response attribution mismatch')
                for number in included:
                    actions[number]['acknowledged_calls'].append(pending_call)
            pending_call = None
    require(end is not None, 'Incomplete trace. No terminal event')
    require(end['mode'] == 'agent' and end['run_id'] == run, 'Wrong terminal result')
    require((end['actions'],end['model_calls']) == (len(actions),len(requests)), 'Terminal counters disagree')
    if end['status'] == 'completed':
        require(end['stop_reason'] == (stopped or 'direct_answer'), 'Terminal reason mismatch')
        require(end['tool_budget_exhausted'] == (len(actions) == limit), 'Terminal budget mismatch')
        require(started and pending_action is None and pending_call is None, 'Incomplete successful run')
    else:
        require(end.get('clinical_score') is None, 'Failure cannot carry a clinical score')
    # An acknowledged limitation is not delivery of its underlying records.
    summary = []
    for number, action in actions.items():
        has_evidence = (action['observation'] == 'prepared' and action['outcome'] == 'success'
                        and bool(action['acknowledged_calls']) and action['resources'] > 0)
        summary.append(dict(action=number, turn=action['turn'], outcome=action['outcome'],
                            retrieved_resources=action['resources'], observation=action['observation'],
                            response_calls=action['acknowledged_calls'], evidence_in_request=has_evidence))
    return dict(status=end['status'], stop_reason=end['stop_reason'], model_calls=len(requests), actions=summary)


def review_directory(directory):
    with (directory/'trace.jsonl').open(encoding='utf-8') as source:
        events = [json.loads(line) for line in source]
    result = review(events)
    require(events[-1]['result'] == json.loads((directory/'result.json').read_text()), 'Result file mismatch')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    try:
        result = review_directory(args.directory)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(str(error) if isinstance(error, TraceError) else 'Unreadable or malformed consultation log')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
