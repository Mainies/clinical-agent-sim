"""LangGraph orchestration for a bounded, single-question chart consultation."""
import asyncio
import copy
import hashlib
from importlib.metadata import version
import json
import time
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context

from dataclasses import asdict
from .agent import ChatModel, presenting_evidence
from .provenance import record_ids
from .capabilities import FINISH
from .events import matched_actions, outputs
from .evidence import digest, fingerprint, resources
from .harness import (AgentPolicy, BudgetController, ChartGateway, Limits, ModelProvider,
                      Profile, RunRecorder, SerialPolicy, ToolExecutor)
from .rendering import ObservationRenderer
from .working_memory import WorkingMemory
from .review_access import index_for
from . import observation_search
from .view_access import membership
from .fhir_access import InfrastructureError, ToolInputError
from .mcp_client import chart_session


class InvalidDecision(ValueError):
    """A malformed policy or model response, distinct from a host failure."""


class ConsultationState(TypedDict):
    messages: list
    turn: int
    actions: int
    model_calls: int
    stop_reason: str
    pending_call: dict | None
    answer: str | None
    route: str


def build_graph(model_node, tool_node, final_node):
    graph = StateGraph(ConsultationState)
    graph.add_node('model', model_node)
    graph.add_node('chart_tool', tool_node)
    graph.add_node('final_answer', final_node)
    graph.add_edge(START, 'model')
    graph.add_conditional_edges('model', lambda state: state['route'],
                                {'tool': 'chart_tool', 'final': 'final_answer', 'done': END})
    graph.add_conditional_edges('chart_tool', lambda state: state['route'],
                                {'model': 'model', 'final': 'final_answer'})
    graph.add_edge('final_answer', END)
    # No retries, checkpointer, cross-question memory or background tracing.
    return graph.compile()


FINAL = {'role': 'user', 'content': 'Retrieval has ended. Answer the original question concisely, cite evidence and state any important limitations.'}


class ConsultationEngine:
    def __init__(self, profile=None, *, policy: AgentPolicy | None = None, provider=ChatModel,
                 session=chart_session, renderer=ObservationRenderer, budget=BudgetController,
                 transport='stdio', final_instruction=None):
        self.profile = profile or Profile()
        self.policy = policy or SerialPolicy()
        if self.policy.name != self.profile.policy:
            raise ValueError('Profile requires a different registered policy')
        self.provider, self.session, self.renderer, self.budget = provider, session, renderer, budget
        self.transport = transport
        self.final_message = FINAL if final_instruction is None else {'role': 'user', 'content': final_instruction}

    def run(self, access: ChartGateway, config, question, log: RunRecorder, model: ModelProvider | None = None):
        try:
            with tracing_context(enabled=False):
                return asyncio.run(_run(self, access, self.profile.configure(config), question, log, model))
        except Exception as error:
            return failure(log, error)


async def _run(engine, access, config, question, log, model):
    if getattr(access, 'chart_only', False):
        # Only the built-in deterministic navigation check may consume these
        # snapshots. A model name, endpoint or injected provider is insufficient.
        from .navigation_script import NavigationScript
        if type(model) is not NavigationScript:
            raise ValueError('This snapshot is for chart review only')
    profile = engine.profile
    limits = profile.limits
    if profile.accounting == 'usage' and engine.budget is BudgetController:
        from .harness import UsageBudgetController
        budget = UsageBudgetController(limits)
    else:
        budget = engine.budget(limits)
    memory = WorkingMemory() if profile.memory != 'off' else None
    remaining = budget.remaining
    max_actions = limits.actions
    registry = profile.registry()
    renderer = engine.renderer(profile.renderer)
    model = model or engine.provider(config)
    tool_transport = engine.transport
    state = ConsultationState(messages=profile.messages(access, question), turn=0, actions=0, model_calls=0,
                              pending_call=None, answer=None, route='model', stop_reason='direct_answer')
    opening = state['messages'][1]['content']
    presentation, ref = presenting_evidence(access)
    initial = []
    if ref and ('Presenting statement from chart: ' + presentation) in opening.removesuffix(question):
        initial = record_ids(resources({'fhir': access.expected[ref]}))
    versions = {key: r.get('meta', {}).get('versionId') for key, r in access.expected.items()}
    operations = {entry['operation'] for entry in registry.entries.values()}
    view_index = membership(list(access.expected.values())) if 'clinical_view' in operations else None
    if 'chart_review' in operations:
        view_index = dict(view_index or {}, chart_review=index_for(list(access.expected.values())))
    if observation_search.NAME in operations:
        view_index = dict(view_index or {}, observation_search=observation_search.index_for(access.expected.values()))
    log.emit('started', mode='agent', context_receipts=1, snapshot_versions=versions,
             view_index=view_index, view_base=access.base if view_index is not None else None, initial_records=initial,
             opening_sha256=digest(opening), instructions_sha256=digest(state['messages'][0]['content']),
             profile_sha256=fingerprint(asdict(profile)), tools_sha256=fingerprint(registry.entries), model=config.public(), question=question,
             patient=access.patient_ref, runtime='langgraph', tool_transport='mcp-' + tool_transport,
             profile=asdict(profile), capabilities=registry.entries, policy_version=engine.policy.version,
             renderer_version=renderer.version, builtin_renderer=type(renderer) is ObservationRenderer,
             provider=type(model).__name__,
             prompt_version='consultation-2', scope=access.snapshot_info,
             runtime_versions={name: version(name) for name in ('langgraph', 'mcp')},
             snapshot_sha256=hashlib.sha256(json.dumps(access.expected, sort_keys=True).encode()).hexdigest(),
             budgets={**asdict(limits), 'context_accounting': budget.label})
    observations = {}
    chart: ToolExecutor
    async with asyncio.timeout(remaining()), engine.session(
            access, log, max_actions, remaining(), tool_transport, registry=registry) as chart:
        available_tools = chart.tools + [copy.deepcopy(FINISH)]

        async def invoke(s, final):
            s['turn'] += 1
            tools = [] if final else available_tools
            used = False

            async def complete(messages):
                nonlocal used
                if used:
                    raise OverflowError('Only one provider request per policy decision')
                used = True
                return await request(s, messages, tools, final)

            decision = await engine.policy.decide(copy.deepcopy(s['messages']), copy.deepcopy(tools), complete, final)
            remaining()
            log.emit('policy_decision', turn=s['turn'], call=s['model_calls'] if used else None,
                     final=final, decision=decision)
            if not isinstance(decision, dict) or not isinstance(decision.get('tool_calls', []), list):
                raise InvalidDecision('Expected an assistant decision')
            return decision

        def prepare(messages, tools, final):
            payload = {'model': config.model, 'messages': copy.deepcopy(messages),
                       config.token_parameter: limits.final_output if final else limits.retrieval_output}
            if not final:
                payload.update(tools=tools, tool_choice='auto', parallel_tool_calls=False)
            if config.reasoning_effort:
                payload['reasoning_effort'] = config.reasoning_effort
            if hasattr(model, 'prepare'):
                payload = model.prepare(payload)
            return payload

        def fits(messages, tools, final):
            # Preview the same wire envelope without consuming a call, changing
            # the active usage anchor, or emitting speculative growth events.
            preview = copy.copy(budget)
            try:
                estimate = preview.reserve(messages, tools, None)
                preview.reserve_wire(prepare(messages, tools, final), estimate, None)
                return True
            except OverflowError:
                return False

        async def request(s, messages, tools, final):
            estimate = budget.reserve(messages, tools, log)
            payload = prepare(messages, tools, final)
            estimate, wire_bytes = budget.reserve_wire(payload, estimate, log)
            timeout = remaining()
            s['model_calls'] += 1
            link = dict(turn=s['turn'], call=s['model_calls'], final=final)
            included = matched_actions(payload, observations)
            log.emit('model_request', **link, accounting_basis=getattr(budget, 'basis', budget.label),
                     estimated_context=estimate, wire_bytes=wire_bytes, payload=payload,
                     payload_sha256=fingerprint(payload), observation_actions=included)
            try:
                response = await asyncio.to_thread(model.complete, payload, timeout=timeout)
            except (Exception, asyncio.CancelledError) as error:
                log.emit('model_failure', **link, error_type=type(error).__name__)
                raise
            if hasattr(budget, 'record_usage'):
                budget.record_usage(response.get('usage') if isinstance(response, dict) else None)
            log.emit('model_response', **link, response=response,
                     usage=response.get('usage') if isinstance(response, dict) else None,
                     observation_actions=included,
                     delivered_tool_calls=[identity for identity, _ in outputs(payload)])
            remaining()
            try:
                if response.get('model', config.model) != config.model:
                    raise InvalidDecision('Provider returned a different model identity')
                if len(response['choices']) != 1:
                    raise InvalidDecision('Expected one provider choice')
                choice = response['choices'][0]
                if not isinstance(choice, dict) or 'message' not in choice:
                    raise InvalidDecision('Missing assistant message')
            except (KeyError, IndexError, TypeError, AttributeError) as error:
                raise InvalidDecision('Malformed model response') from error
            if choice.get('finish_reason') == 'length':
                raise OverflowError('Model response reached its output limit; incomplete output is not graded')
            message = choice['message']
            if not isinstance(message, dict) or message.get('refusal'):
                raise InvalidDecision('Provider refused or returned an invalid message')
            expected = 'tool_calls' if message.get('tool_calls') else 'stop'
            # Scripted policies can omit provider-specific metadata.
            if ('finish_reason' in choice or isinstance(model, ChatModel)) and choice.get('finish_reason') != expected:
                raise InvalidDecision('Provider did not complete the expected response type')
            return message

        def accept_answer(s, message):
            if message.get('tool_calls') or not isinstance(message.get('content'), str) or not message['content'].strip():
                raise InvalidDecision('Model did not produce a final text answer')
            s.update(answer=message['content'], route='done', pending_call=None)
            return s

        async def model_node(s):
            log.emit('graph_node', node='model')
            if s['actions'] >= max_actions:
                return {**s, 'route': 'final', 'stop_reason': 'action_limit'}
            message = await invoke(s, False)
            calls = message.get('tool_calls', [])
            if not calls:
                return accept_answer(s, message)
            if len(calls) != 1:
                raise InvalidDecision('Expected one serial tool call per model turn')
            call = calls[0]
            if (not isinstance(call, dict) or not isinstance(call.get('id'), str) or not call['id']
                    or not isinstance(call.get('function'), dict)
                    or not isinstance(call['function'].get('name'), str)
                    or not isinstance(call['function'].get('arguments'), str)):
                raise InvalidDecision('Malformed tool call')
            s['messages'].append({'role': 'assistant', 'content': message.get('content'), 'tool_calls': calls})
            if call['function']['name'] == 'finish_retrieval':
                try:
                    finish_args = json.loads(call['function']['arguments'])
                except ValueError as error:
                    raise InvalidDecision('Malformed finish arguments') from error
                if finish_args != {}:
                    raise InvalidDecision('finish_retrieval expects empty arguments')
                s['messages'].append({'role': 'tool', 'tool_call_id': call['id'],
                                      'content': 'Retrieval complete. Provide your final answer.'})
                return {**s, 'route': 'final', 'stop_reason': 'finish_retrieval'}
            return {**s, 'pending_call': call, 'route': 'tool'}

        async def tool_node(s):
            log.emit('graph_node', node='chart_tool')
            call = s['pending_call']
            name = call['function']['name']
            s['actions'] += 1  # Invalid attempts also consume the budget.
            link = dict(turn=s['turn'], action=s['actions'], tool_call_id=call['id'], name=name)
            operation = registry.entries.get(name, {}).get('operation', name)
            log.emit('tool_attempt', **link, operation=operation, raw_arguments=call['function']['arguments'],
                     remaining_actions=max_actions-s['actions'])
            cached = None
            audit_start = len(chart.audit)
            try:
                try:
                    arguments = json.loads(call['function']['arguments'])
                except ValueError as error:
                    raise ToolInputError('Malformed tool arguments') from error
                cached = memory.lookup(name, arguments) if memory else None
                result = (cached.result if cached else
                          await chart.execute(name, arguments, timeout=min(20, remaining())))
            except ToolInputError as error:
                arguments = call['function']['arguments']
                result = {'tool_error': str(error)}
            except (Exception, asyncio.CancelledError) as error:
                log.emit('tool_failure', **link, error_type=type(error).__name__, http=chart.audit[audit_start:])
                raise
            outcome = ('input_error' if 'tool_error' in result else
                       'http_error' if result.get('http_status') != 200 else 'success')
            index = resources(result)
            header = memory.remember(s['actions'], name, arguments, result) if memory and outcome == 'success' else ''
            log.emit('tool_result', **link, arguments=arguments, outcome=outcome,
                     recalled_from=cached.action if cached else None, coverage=header,
                     resources=index, result=result, http=chart.audit[audit_start:])
            remaining()
            try:
                if hasattr(renderer, 'project'):
                    content, represented = renderer.project(operation, result, index)
                else:
                    content, represented = renderer.render(operation, result), None
                allowed = record_ids(index)
                if represented is not None and (not isinstance(represented, list) or
                                                 any(row not in allowed for row in represented)):
                    raise ValueError('Renderer reported evidence outside the tool result')
            except Exception as error:
                raise InfrastructureError('Chart observation rendering failed') from error
            if header:
                content = header + '\n' + content
            observation = {'role': 'tool', 'tool_call_id': call['id'], 'content': content}
            proposed = s['messages'] + [observation]

            def decide(messages):
                # Only built-in, pure adapters can be previewed. Custom providers
                # still get the dispatch-time wire check.
                if (profile.context_strategy == 'legacy' or type(engine.policy) is not SerialPolicy
                        or type(model) is not ChatModel):
                    return budget.after_observation(messages, available_tools, engine.final_message, s['actions'], profile.context_strategy)
                if not fits(messages + [engine.final_message], [], True):
                    return 'observation_withheld'
                if s['actions'] >= max_actions:
                    return 'action_limit'
                return None if fits(messages, available_tools, False) else 'context_limit'

            masked = []
            if profile.memory == 'mask':
                proposed, reason, masked = memory.fit(proposed, s['actions'], decide)
            else:
                reason = decide(proposed)
            withheld = reason == 'observation_withheld'
            if withheld:
                observation['content'] = 'Response withheld because it exceeds the context budget. No partial clinical content was delivered. Finalize with this limitation.'
                log.emit('context_response_withheld', action=s['actions'])
            text_hash = digest(observation['content'])
            observations[s['actions']] = (call['id'], text_hash)
            log.emit('observation', **link, withheld=withheld, masked_actions=masked, observation=observation,
                     represented=[] if withheld or outcome != 'success' else represented,
                     content_sha256=text_hash, content_bytes=len(observation['content'].encode()),
                     next_step='final' if reason else 'model', reason=reason)
            return {**s, 'messages': proposed, 'pending_call': None,
                    'stop_reason': reason or 'direct_answer', 'route': 'final' if reason else 'model'}

        async def final_node(s):
            log.emit('retrieval_stopped', reason=s['stop_reason'], actions=s['actions'])
            log.emit('graph_node', node='final_answer')
            s['messages'].append(dict(engine.final_message))
            return accept_answer(s, await invoke(s, True))

        graph = build_graph(model_node, tool_node, final_node)
        state = await graph.ainvoke(state, config={'recursion_limit': max_actions * 2 + 4, 'callbacks': []})
    return log.finish(status='completed', mode='agent', runtime='langgraph', tool_transport='mcp-' + tool_transport,
                      answer=state['answer'], actions=state['actions'], model_calls=state['model_calls'],
                      tool_budget_exhausted=state['actions'] == max_actions,
                      stop_reason=state['stop_reason'], elapsed_seconds=round(time.monotonic() - budget.started, 2), clinical_score=None)


def run_graph(access, config, question, log, model=None, max_actions=8, wall_seconds=180,
              initial_context=32768, max_context=65536, tool_transport='stdio'):
    limits = Limits(actions=max_actions, wall_seconds=wall_seconds, context_initial=initial_context,
                    context_max=max_context)
    return ConsultationEngine(Profile(limits=limits, context_strategy='legacy'), transport=tool_transport).run(access, config, question, log, model)


def failure(log, error):
    # AnyIO transport cleanup may wrap the graph error in nested task groups.
    while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
        error = error.exceptions[0]
    if isinstance(error, TimeoutError):
        status, message = 'infrastructure_failure', 'Run exceeded wall-time limit'
    elif isinstance(error, OverflowError):
        status, message = 'budget_exhausted', str(error)
    elif isinstance(error, InfrastructureError):
        status, message = 'infrastructure_failure', str(error)
    elif isinstance(error, InvalidDecision):
        status, message = 'invalid_model_response', str(error)
    else:
        status, message = 'infrastructure_failure', f'Graph or MCP transport stopped ({type(error).__name__})'
    return log.finish(status=status, stop_reason=status, mode='agent', runtime='langgraph', error=message, clinical_score=None)
