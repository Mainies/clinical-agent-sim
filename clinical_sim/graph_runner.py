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
from .agent import ChatModel
from .capabilities import FINISH
from .events import matched_actions, outputs
from .evidence import digest, fingerprint, resources
from .harness import (AgentPolicy, BudgetController, ChartGateway, Limits, ModelProvider,
                      Profile, RunRecorder, SerialPolicy, ToolExecutor)
from .rendering import ObservationRenderer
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
                 transport='stdio'):
        self.profile = profile or Profile()
        self.policy = policy or SerialPolicy()
        if self.policy.name != self.profile.policy:
            raise ValueError('Profile requires a different registered policy')
        self.provider, self.session, self.renderer, self.budget = provider, session, renderer, budget
        self.transport = transport

    def run(self, access: ChartGateway, config, question, log: RunRecorder, model: ModelProvider | None = None):
        try:
            with tracing_context(enabled=False):
                return asyncio.run(_run(self, access, self.profile.configure(config), question, log, model))
        except Exception as error:
            return failure(log, error)


async def _run(engine, access, config, question, log, model):
    profile = engine.profile
    limits = profile.limits
    budget = engine.budget(limits)
    remaining = budget.remaining
    max_actions = limits.actions
    registry = profile.registry()
    renderer = engine.renderer(profile.renderer)
    model = model or engine.provider(config)
    tool_transport = engine.transport
    state = ConsultationState(messages=profile.messages(access, question), turn=0, actions=0, model_calls=0,
                              pending_call=None, answer=None, route='model', stop_reason='direct_answer')
    log.emit('started', mode='agent', model=config.public(), question=question,
             patient=access.patient_ref, runtime='langgraph', tool_transport='mcp-' + tool_transport,
             profile=asdict(profile), capabilities=registry.entries, policy_version=engine.policy.version,
             renderer_version=renderer.version, provider=type(model).__name__,
             prompt_version='consultation-1', scope=access.snapshot_info,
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

        async def request(s, messages, tools, final):
            estimate = budget.reserve(messages, tools, log)
            payload = {'model': config.model, 'messages': copy.deepcopy(messages),
                       config.token_parameter: limits.final_output if final else limits.retrieval_output}
            if not final:
                payload.update(tools=tools, tool_choice='auto', parallel_tool_calls=False)
            if config.reasoning_effort:
                payload['reasoning_effort'] = config.reasoning_effort
            if hasattr(model, 'prepare'):
                payload = model.prepare(payload)
            timeout = remaining()
            s['model_calls'] += 1
            link = dict(turn=s['turn'], call=s['model_calls'], final=final)
            included = matched_actions(payload, observations)
            log.emit('model_request', **link, estimated_context=estimate, payload=payload,
                     payload_sha256=fingerprint(payload), observation_actions=included)
            try:
                response = await asyncio.to_thread(model.complete, payload, timeout=timeout)
            except (Exception, asyncio.CancelledError) as error:
                log.emit('model_failure', **link, error_type=type(error).__name__)
                raise
            log.emit('model_response', **link, response=response,
                     usage=response.get('usage') if isinstance(response, dict) else None,
                     observation_actions=included,
                     delivered_tool_calls=[identity for identity, _ in outputs(payload)])
            remaining()
            try:
                choice = response['choices'][0]
                if not isinstance(choice, dict) or 'message' not in choice:
                    raise InvalidDecision('Missing assistant message')
            except (KeyError, IndexError, TypeError) as error:
                raise InvalidDecision('Malformed model response') from error
            if choice.get('finish_reason') == 'length':
                raise OverflowError('Model response reached its output limit; incomplete output is not graded')
            return choice['message']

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
            audit_start = len(chart.audit)
            try:
                try:
                    arguments = json.loads(call['function']['arguments'])
                except ValueError as error:
                    raise ToolInputError('Malformed tool arguments') from error
                result = await chart.execute(name, arguments, timeout=min(20, remaining()))
            except ToolInputError as error:
                arguments = call['function']['arguments']
                result = {'tool_error': str(error)}
            except (Exception, asyncio.CancelledError) as error:
                log.emit('tool_failure', **link, error_type=type(error).__name__, http=chart.audit[audit_start:])
                raise
            outcome = ('input_error' if 'tool_error' in result else
                       'http_error' if result.get('http_status') != 200 else 'success')
            log.emit('tool_result', **link, arguments=arguments, outcome=outcome,
                     resources=resources(result), result=result, http=chart.audit[audit_start:])
            remaining()
            try:
                content = renderer.render(operation, result)
            except Exception as error:
                raise InfrastructureError('Chart observation rendering failed') from error
            observation = {'role': 'tool', 'tool_call_id': call['id'], 'content': content}
            proposed = s['messages'] + [observation]
            reason = budget.after_observation(proposed, available_tools, FINAL, s['actions'], profile.context_strategy)
            withheld = reason == 'observation_withheld'
            if withheld:
                observation['content'] = 'Response withheld because it exceeds the context budget. No partial clinical content was delivered. Finalize with this limitation.'
                log.emit('context_response_withheld', action=s['actions'])
            text_hash = digest(observation['content'])
            observations[s['actions']] = (call['id'], text_hash)
            log.emit('observation', **link, withheld=withheld, observation=observation,
                     content_sha256=text_hash, content_bytes=len(observation['content'].encode()),
                     next_step='final' if reason else 'model', reason=reason)
            return {**s, 'messages': proposed, 'pending_call': None,
                    'stop_reason': reason or 'direct_answer', 'route': 'final' if reason else 'model'}

        async def final_node(s):
            log.emit('retrieval_stopped', reason=s['stop_reason'], actions=s['actions'])
            log.emit('graph_node', node='final_answer')
            s['messages'].append(dict(FINAL))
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
