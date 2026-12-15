"""Check one v2 or v3 agent trace offline and print a summary without clinical content."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from . import observation_search, review_access
from .fhir_access import InfrastructureError, ToolInputError
from .working_memory import WorkingMemory
from .view_access import VERSION as VIEW_VERSION, page_result, parameters
from .events import outputs, ACTORS, VERSION, matched_actions
from .evidence import digest, fingerprint, resources
from .provenance import EvidenceLedger, contains_opening, record_ids
from .rendering import ObservationRenderer


class TraceError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise TraceError(reason)


def check_decisions(events, serial):
    """Link completed decisions to calls, charged operations, and the terminal answer."""
    responses = {}
    decision = None
    turn = 0
    final = False
    for event in events:
        kind = event['kind']
        if kind == 'model_response':
            require(event['turn'] == turn + 1 and event['turn'] not in responses, 'Unexpected response turn')
            responses[event['turn']] = event
        elif kind == 'policy_decision':
            turn += 1
            require(decision is None and event['turn'] == turn and event['final'] == final, 'Unexpected decision')
            response = responses.get(turn)
            require(event['call'] == (response['call'] if response else None), 'Decision call mismatch')
            decision = event['decision']
            if serial:
                require(response is not None, 'Missing serial response')
                choices = response['response']['choices']
                require(len(choices) == 1 and choices[0]['message'] == decision, 'Decision differs from provider')
                expected = 'tool_calls' if decision.get('tool_calls') else 'stop'
                require(choices[0].get('finish_reason', expected) == expected, 'Incomplete provider response')
        elif kind in ('tool_attempt', 'retrieval_stopped'):
            calls = (decision or {}).get('tool_calls') or []
            if kind == 'tool_attempt':
                require(not final and event['turn'] == turn and len(calls) == 1, 'Missing tool decision')
                call = calls[0]
                require((call['id'], call['function']['name'], call['function']['arguments']) ==
                        (event['tool_call_id'], event['name'], event['raw_arguments']), 'Tool decision mismatch')
            else:
                if event['reason'] == 'finish_retrieval':
                    require(len(calls) == 1 and calls[0]['function']['name'] == 'finish_retrieval'
                            and json.loads(calls[0]['function']['arguments']) == {}, 'Missing finish decision')
                else:
                    require(decision is None, 'Unconsumed decision before forced stop')
                final = True
            decision = None
        elif kind == 'finished':
            require(decision and not decision.get('tool_calls') and decision.get('content') == event['result']['answer'],
                    'Terminal answer differs from policy')


def require_projection_version(entry, current, *, replayable=()):
    # The preset has its own version. Its output schema pins the actual page format.
    recorded = entry['output_schema']['properties']['view']['properties']['version']['const']
    require(recorded == current or recorded in replayable,
            f'Chart projection version {recorded} differs from version {current}. '
            'Replay this trace with the original checkout that produced it.')
    return recorded


def verified_bodies(event, opening, refs):
    """Only exact, ordered GET receipts may back a page, including supporting reads."""
    reads = event['http']
    require(len(reads) == len(refs), 'Missing or extra page reads')
    for read, ref in zip(reads, refs, strict=True):
        require(read['method'] == 'GET' and read['status'] == 200, 'Invalid page read')
        if opening.get('view_base'):
            require(read['url'] == opening['view_base'] + '/' + ref, 'Page read URL mismatch')
        else:
            # Early clinical view traces recorded just the path suffix.
            require(urlsplit(read['url']).path.endswith('/' + ref), 'Clinical view read path mismatch')
    return [read['body'] for read in reads]


def check_review(event, opening):
    entry = opening['capabilities'][event['name']]
    version = require_projection_version(entry, review_access.VERSION, replayable=('2', '3', '4'))
    require(not (entry['fixed'].keys() & event['arguments'].keys()), 'Overridden review preset')
    arguments = {**entry['fixed'], **event['arguments']}
    try:
        page, refs = review_access.select(opening['view_index']['chart_review'], arguments, version=version)
        require(opening.get('view_base'), 'Missing chart review base')
        expected = review_access.page_result(page, refs, verified_bodies(event, opening, refs))
    except (InfrastructureError, ToolInputError) as error:
        raise TraceError('Cannot reconstruct chart review page') from error
    require(expected == event['result'], 'Chart review differs from source records')


def check_view(event, opening):
    entry = opening['capabilities'][event['name']]
    version = require_projection_version(entry, VIEW_VERSION, replayable=('2',))
    require(not (entry['fixed'].keys() & event['arguments'].keys()), 'Overridden view preset')
    name, offset, limit = parameters({**entry['fixed'], **event['arguments']})
    index = opening['view_index'][name]
    reads = event['http']
    try:
        expected = page_result(name, offset, len(index), [item['body'] for item in reads],
                               version=version, projection=opening['view_index'])
    except (InfrastructureError, ValueError) as error:
        raise TraceError('Cannot reconstruct clinical view') from error
    require(offset <= len(index) and [row['reference'] for row in expected['sources']] == index[offset:offset+limit],
            'Clinical view differs from pinned membership')
    receipts = expected['sources'] + expected.get('support_receipts', [])
    verified_bodies(event, opening, [source['reference'] for source in receipts])
    require(expected == event['result'], 'Clinical view differs from source records')


def check_series(event, opening):
    entry = opening['capabilities'][event['name']]
    require_projection_version(entry, observation_search.VERSION)
    require(not (entry['fixed'].keys() & event['arguments'].keys()), 'Overridden series preset')
    arguments = {**entry['fixed'], **event['arguments']}
    try:
        page, refs = observation_search.select(opening['view_index'][observation_search.NAME], arguments)
        require(opening.get('view_base'), 'Missing observation search base')
        expected = observation_search.page_result(page, verified_bodies(event, opening, refs))
    except (ToolInputError, InfrastructureError) as error:
        raise TraceError('Cannot reconstruct observation page') from error
    require(expected == event['result'], 'Observation page differs from source records')


def check_projection(event, action, renderer):
    """Verify the built-in projection by rendering the recorded result again."""
    represented = event['represented']
    index = record_ids(action['index'])
    require(represented is None or all(row in index for row in represented), 'Foreign projection reference')
    if event['withheld'] or action['outcome'] != 'success':
        require(represented == [], 'Withheld or unsuccessful result credited')
    if renderer is not None and not event['withheld']:
        content = renderer.render(action['operation'], action['result'])
        if action.get('header'):
            content = action['header'] + '\n' + content
        require(content == event['observation']['content'], 'Rendered content differs from result')
        if action['outcome'] == 'success':
            require(represented == index, 'Rendered resource index mismatch')
    action['represented'] = None if represented is None else len(represented)


def review(events):
    try:
        return _review(list(events))
    except TraceError:
        raise
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as error:
        raise TraceError('Malformed consultation trace') from error


def _review(events):
    """Reconstruct attempts and exact observation inclusion from the recorded wire bodies."""
    opening = None
    version = events[0].get('trace_version') if events else None
    require(version in (2, VERSION), 'Expected a v2 or v3 trace')
    ledger = EvidenceLedger()
    memory = None
    masked = set()
    renderer = None
    serial = False
    run = end = pending_call = pending_action = None
    elapsed = -1
    actions, observations, requests = {}, {}, {}
    started = False
    limit = None
    stopped = None
    for index, event in enumerate(events, 1):
        require(end is None, 'Event after terminal result')
        require(event.get('trace_version') == version, 'Mixed trace versions')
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
            if version == VERSION:
                context = events[0]
                if 'task_profile_sha256' in context or 'clinician_task' in context:
                    require(context['kind'] == 'workspace_context' and
                            fingerprint([context['clinician_task'], event['profile']]) == context['task_profile_sha256'],
                            'Task selection differs from effective profile')
                require(fingerprint(event['profile']) == event['profile_sha256'], 'Profile changed')
                require(fingerprint(event['capabilities']) == event['tools_sha256'], 'Tool contract changed')
                opening = event
                if event['profile'].get('memory', 'off') != 'off':
                    memory = WorkingMemory()
                serial = event['profile']['policy'] == 'serial'
                if event['builtin_renderer']:
                    renderer = ObservationRenderer(event['profile']['renderer'], version=event['renderer_version'])
                    require(event['renderer_version'] == renderer.version, 'Unsupported renderer version')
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
            if opening:
                operation = opening['capabilities'].get(event['name'], {}).get('operation', event['name'])
                require(operation == event['operation'], 'Incorrect routed operation')
            pending_action = number
            actions[number] = dict(turn=event['turn'], tool_call_id=event['tool_call_id'], name=event['name'],
                                   outcome='pending', resources=0, observation='none', acknowledged_calls=[],
                                   operation=event['operation'], raw=event['raw_arguments'], represented=None)
        elif kind in ('tool_result','tool_failure','observation'):
            number = event['action']
            require(number == pending_action, 'Unmatched tool event')
            action = actions[number]
            require(all(event[k] == action[k] for k in ('turn','tool_call_id','name')), 'Tool correlation mismatch')
            if kind in ('tool_result', 'tool_failure'):
                action['http_reads'] = len(event.get('http', []))
            if kind == 'observation':
                require(action['outcome'] != 'pending', 'Observation without result')
                message = event['observation']
                checksum = digest(message['content'])
                require(message['tool_call_id'] == action['tool_call_id'] and checksum == event['content_sha256']
                        and len(message['content'].encode()) == event['content_bytes'], 'Observation mismatch')
                if version == VERSION:
                    check_projection(event, action, renderer)
                for old in event.get('masked_actions', []):
                    require(memory and opening['profile']['memory'] == 'mask' and old in observations
                            and old in memory.headers and old not in masked, 'Invalid masked action')
                    masked.add(old)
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
                result = event['result']
                outcome = ('input_error' if 'tool_error' in result else
                           'success' if result.get('http_status') == 200 else 'http_error')
                require(outcome == event['outcome'], 'Incorrect recorded tool outcome')
                if opening:
                    raw = action['raw']
                    expected = raw if outcome == 'input_error' else json.loads(raw)
                    require(expected == event['arguments'], 'Query differs from tool attempt')
                header, recalled = '', None
                if memory and outcome == 'success':
                    cached = memory.lookup(action['name'], event['arguments'])
                    if cached:
                        require(not event['http'] and cached.result == result, 'Invalid replayed result')
                        recalled = cached.action
                    header = memory.remember(number, action['name'], event['arguments'], result)
                require(event.get('coverage', '') == header and event.get('recalled_from') == recalled,
                        'Memory attribution mismatch')
                if outcome == 'success' and recalled is None:
                    if action['operation'] == 'clinical_view':
                        check_view(event, opening)
                    elif action['operation'] == 'chart_review':
                        check_review(event, opening)
                    elif action['operation'] == observation_search.NAME:
                        check_series(event, opening)
                action['header'] = header
                action['recalled_from'] = recalled
                action.update(outcome=outcome, resources=len(event['resources']), index=event['resources'], result=result)
        elif kind == 'model_request':
            number = event['call']
            require(number == len(requests)+1 and pending_call is None and pending_action is None,
                    'Unexpected serial model call')
            require(event['final'] == (stopped is not None), 'Wrong provider phase')
            if event['final']:
                require(not event['payload'].get('tools'), 'Final request advertised tools')
            require(fingerprint(event['payload']) == event['payload_sha256'], 'Provider payload mismatch')
            if 'wire_bytes' in event:
                require(event['wire_bytes'] == len(json.dumps(event['payload'], ensure_ascii=False).encode()),
                        'Prepared request size mismatch')
                require(0 < event['estimated_context'] <= opening['budgets']['context_max'],
                        'Invalid context estimate')
            if opening and serial and number == 1:
                wire = event['payload']
                instructions = wire.get('instructions') if 'instructions' in wire else wire['messages'][0]['content']
                require(digest(instructions) == opening['instructions_sha256'], 'Instructions mismatch')
                require(contains_opening(wire, opening['opening_sha256']), 'Opening packet mismatch')
            if memory and serial:
                sent = list(outputs(event['payload']))
                for index_, (identity, checksum) in observations.items():
                    expected = digest(memory.placeholder(index_)) if index_ in masked else checksum
                    actual_id, content = sent[index_ - 1]
                    require(actual_id == identity and digest(content) == expected, 'Memory projection mismatch')
            included = matched_actions(event['payload'], observations)
            require(included == event['observation_actions'], 'Observation attribution mismatch')
            pending_call = number
            requests[number] = (event['turn'], event['final'], included)
        elif kind in ('model_response','model_failure'):
            require(event['call'] == pending_call, 'Unmatched provider event')
            turn, final, included = requests[pending_call]
            require((event['turn'],event['final']) == (turn,final), 'Provider correlation mismatch')
            if kind == 'model_response':
                response = event['response']
                require(event.get('usage') == (response.get('usage') if isinstance(response, dict) else None),
                        'Provider usage mismatch')
                require(included == event['observation_actions'], 'Response attribution mismatch')
                for number in included:
                    actions[number]['acknowledged_calls'].append(pending_call)
            pending_call = None
        if version == VERSION:
            ledger.observe(event)
    require(end is not None, 'Incomplete trace. No terminal event')
    require(end['mode'] == 'agent' and end['run_id'] == run, 'Wrong terminal result')
    require((end['actions'],end['model_calls']) == (len(actions),len(requests)), 'Terminal counters disagree')
    if version == VERSION and started:
        require(ledger.active, 'Missing evidence inventory')
        require(all(end.get(key) == value for key, value in ledger.summary(end).items()), 'Evidence summary mismatch')
    if end['status'] == 'completed':
        if version == VERSION:
            check_decisions(events, serial)
        require(end['stop_reason'] == (stopped or 'direct_answer'), 'Terminal reason mismatch')
        require(end['tool_budget_exhausted'] == (len(actions) == limit), 'Terminal budget mismatch')
        require(started and pending_action is None and pending_call is None, 'Incomplete successful run')
    else:
        require(end.get('clinical_score') is None, 'Failure cannot carry a clinical score')
    # An acknowledged limitation is not delivery of its underlying records.
    summary = []
    for number, action in actions.items():
        has_evidence = (action['observation'] == 'prepared' and action['outcome'] == 'success'
                        and bool(action['acknowledged_calls']) and bool(action['represented']))
        # Only expose a registered operation. A rejected name may be arbitrary model text.
        capability = opening['capabilities'].get(action['name']) if opening else None
        row = dict(action=number, turn=action['turn'], outcome=action['outcome'],
                   operation=capability['operation'] if capability else None,
                   http_reads=action.get('http_reads'), recalled_from=action.get('recalled_from'),
                   retrieved_resources=action['resources'], represented_resources=action['represented'],
                   observation=action['observation'], response_calls=action['acknowledged_calls'],
                   evidence_in_request=has_evidence,
                   evidence_at_answer=(bool(has_evidence and len(requests) in action['acknowledged_calls'])
                                       if serial and end['status'] == 'completed' else None))
        page = action.get('result', {}).get('view')
        if page:
            row['page'] = {k: page[k] for k in ('offset', 'total', 'next_offset', 'tie_before', 'tie_after',
                                                'time_uncertain_count', 'status_uncertain_count') if k in page}
        summary.append(row)
    return dict(trace_version=version, status=end['status'], stop_reason=end['stop_reason'],
                model_calls=len(requests), actions=summary, audit=end.get('audit') if version == VERSION else None)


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
