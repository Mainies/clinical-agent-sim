"""One synthetic GB10 retrieval consultation, and its independent offline replay."""
from dataclasses import asdict, replace
import hashlib
import http.client
import json
import re
from urllib.parse import urlsplit

from clinical_sim import gemma_output, medgemma
from clinical_sim.agent import ChatModel, RunLog
from clinical_sim.evidence import fingerprint
from clinical_sim.fhir_access import FhirAccess, InfrastructureError
from clinical_sim.graph_runner import ConsultationEngine, FINAL
from clinical_sim.harness import Profile
from clinical_sim.trace_review import review_directory
from clinical_sim.view_compare import usage_total
from scripts.retrieval_conditions import BASE, CAP, InitialBudgetProfile, SearchProgress, condition, ordered_suffix
from scripts.study1_retrieval import CASES, PROFILE, QUESTION, scenario


ARMS = ('baseline', 'coverage', 'ordered', 'adaptive', 'fixed-12')
MAX_NEW_TOKENS = 8192


def _config(model, port):
    if model not in gemma_output.VLLM_MODELS or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Expected a supported MedGemma 2 model and a local port')
    return replace(medgemma.config(), model=model, base_url=f'http://127.0.0.1:{port}/v1')


def _parse_reply(result, raw):
    """Keep malformed completions terminal and preserve the original wire digest."""
    choices = result.get('choices')
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        result.update(choices=[], response_error='invalid_choices')
    else:
        choice = choices[0]
        message = choice.get('message')
        if not isinstance(message, dict):
            choice.update(message={}, response_error='invalid_message')
        elif message.get('tool_calls') is None:
            # vLLM can explicitly encode a text response's absent calls as null.
            message.pop('tool_calls', None)
        elif not isinstance(message['tool_calls'], list):
            choice.update(message={}, response_error='invalid_tool_calls')
    if 'usage' in result and not isinstance(result['usage'], dict):
        result['usage'] = None
    return gemma_output.parse_response(result, raw, terminal_framing_errors=True)


class _LocalMedGemma(ChatModel):
    """Use the GB10 native parser, with a direct connection and no redirect handling."""
    def prepare(self, payload):
        return super().prepare({**payload, 'temperature': 0})

    def complete(self, payload, timeout):
        port = urlsplit(self.config.base_url).port
        if (self.config != _config(payload['model'], port) or payload != self.prepare(payload)
                or 'reasoning_effort' in payload):
            raise ValueError('Unexpected GB10 request settings')
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
        try:
            client.request('POST', '/v1/chat/completions', json.dumps(payload, ensure_ascii=False).encode(),
                           {'Content-Type': 'application/json'})
            response = client.getresponse()
            if response.status != 200:
                raise InfrastructureError(f'Local MedGemma returned HTTP {response.status}')
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise InfrastructureError('Local MedGemma response exceeded transport limit')
            result = json.loads(raw)
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise InfrastructureError('Local MedGemma connection or JSON error') from error
        finally:
            client.close()
        if not isinstance(result, dict) or result.get('model') != self.config.model:
            raise InfrastructureError('Local MedGemma did not confirm the requested model')
        return _parse_reply(result, raw)


def local_model(model, port=8000):
    return _LocalMedGemma(_config(model, port))


class _Progress(SearchProgress):
    """Add chronology only when the original fixed-evidence test can prove it."""
    def __init__(self, ordered):
        super().__init__()
        self.ordered = ordered
        self.metadata = {}

    def observe(self, event):
        super().observe(event)
        if event['kind'] == 'tool_result' and event['action'] in self.pages:
            view = event['result']['view']
            # Retain page boundaries, never the values or the answer key.
            keys = ('query', 'order', 'total', 'offset', 'next_offset', 'time_uncertain_count', 'tie_after')
            self.metadata[event['action']] = dict({k: view[k] for k in keys}, rows=range(len(view['rows'])))

    def suffix(self):
        if not self.ordered or len({page[0] for page in self.pages.values()}) != 1:
            return ''
        visible = [page for n, page in self.metadata.items() if n not in self.masked]
        if not visible:
            return ''
        try:
            return ordered_suffix(visible)
        except ValueError:
            # A gap, tie, uncertain time or completed series earns only the count.
            return ''

    def notice(self):
        return super().notice() + self.suffix()


def notice_for(events, ordered=False):
    progress = _Progress(ordered)
    for event in events:
        progress.observe(event)
    return progress.notice()


def retrieval_profile(profile_type=Profile, max_new_tokens=MAX_NEW_TOKENS):
    profile = profile_type.load(PROFILE)
    if max_new_tokens is None:
        # Trials predating the GB10 override used the shared profile verbatim.
        return profile
    # A tool-enabled turn may itself produce the final answer.
    return replace(profile, limits=replace(profile.limits, retrieval_output=max_new_tokens,
                                           final_output=max_new_tokens))


def _engine(arm, progress, max_new_tokens=MAX_NEW_TOKENS):
    if arm not in ARMS:
        raise ValueError('Unknown retrieval arm')
    if arm == 'fixed-12':
        profile = retrieval_profile(Profile, max_new_tokens)
        return ConsultationEngine(replace(profile, limits=replace(profile.limits, actions=CAP)))
    profile = retrieval_profile(InitialBudgetProfile, max_new_tokens)
    if arm == 'ordered':
        engine = condition(profile, 'coverage', progress)
        engine.policy.version += '-ordered-v1'
        return engine
    return condition(profile, arm, progress)


def _fixture(chart, base):
    if type(chart) is not int or not 0 <= chart < len(CASES):
        raise ValueError('Expected a synthetic chart index')
    if not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/fhir', base) or not urlsplit(base).port:
        raise ValueError('Expected a local disposable FHIR server')
    records, truth, target = scenario(f'grid{chart}', *CASES[chart])
    bundle = {'entry': [{'resource': r} for r in records]}
    return FhirAccess(bundle, base), truth, target


def run_cell(folder, chart, arm, model, fhir_base, *, max_new_tokens=MAX_NEW_TOKENS):
    """The caller has already published this fixture to its disposable HAPI server."""
    if not isinstance(model, _LocalMedGemma):
        raise ValueError('Retrieval trials require a local MedGemma connection')
    progress = _Progress(arm == 'ordered')
    engine = _engine(arm, progress, max_new_tokens)
    access, _, _ = _fixture(chart, fhir_base)
    log = RunLog(folder, progress.observe)
    engine.run(access, model.config, QUESTION, log, model)
    return measure(log.directory, chart, arm, model.config.model, max_new_tokens=max_new_tokens)


def _check_requests(events, arm, model, engine, access, progress):
    """Reconstruct the exact user messages, including the conditional action grant."""
    opening = None
    actions = 0
    notified = extended = ordered = False
    prefix = engine.profile.messages(access, QUESTION)
    limits = engine.profile.limits
    for event in events:
        progress.observe(event)
        if event['kind'] == 'tool_attempt':
            actions += 1
            if actions > BASE and arm != 'fixed-12' and not extended:
                raise ValueError('Unexpected action beyond initial allowance')
        if event['kind'] == 'model_response' and event['response'].get('model') != model.config.model:
            raise ValueError('Unexpected provider identity')
        if event['kind'] != 'model_request':
            continue
        final, payload = event['final'], event['payload']
        messages = payload['messages']
        if (payload['model'] != model.config.model or payload != model.prepare(payload)
                or 'reasoning_effort' in payload or messages[:2] != prefix
                or payload['max_tokens'] != (limits.final_output if final else limits.retrieval_output)
                or (not final and (not payload.get('tools') or payload.get('parallel_tool_calls') is not False))):
            raise ValueError('Unexpected model request')
        if opening is None:
            opening = event['payload_sha256']
        extra = []
        if final:
            notice = progress.notice() if arm in ('coverage', 'ordered') else ''
            extra = [FINAL['content'] + ('\n' + notice if notice else '')]
            notified = bool(notice)
            ordered = bool(progress.suffix())
        elif arm == 'adaptive' and progress.extend():
            extended = True
            extra = [f'The retrieval allowance has been extended to {CAP} actions in total. '
                     f'{CAP-actions} actions remain.']
        if [m['content'] for m in messages[2:] if m['role'] == 'user'] != extra:
            raise ValueError('Unexpected retrieval intervention')
    return dict(opening=opening, notice=notified, ordered=ordered, extended=extended)


def measure(directory, chart, arm, model_id, *, max_new_tokens=MAX_NEW_TOKENS):
    """Count required references in the answer-producing request. Answers stay ungraded."""
    audit = review_directory(directory)
    events = [json.loads(line) for line in (directory/'trace.jsonl').read_text().splitlines()]
    start = events[0]
    model = local_model(model_id, urlsplit(start['model']['base_url']).port)
    access, truth, target = _fixture(chart, start['view_base'])
    progress = _Progress(arm == 'ordered')
    engine = _engine(arm, progress, max_new_tokens)
    snapshot = hashlib.sha256(json.dumps(access.expected, sort_keys=True).encode()).hexdigest()
    if (start['run_id'] != directory.name or start['question'] != QUESTION or start['model'] != model.config.public()
            or start['patient'] != access.patient_ref or start['snapshot_sha256'] != snapshot
            or start['policy_version'] != engine.policy.version or start['tool_transport'] != 'mcp-stdio'
            or start['profile_sha256'] != fingerprint(asdict(engine.profile))
            or start['tools_sha256'] != fingerprint(engine.profile.registry().entries)
            or start['budgets']['actions'] != engine.profile.limits.actions):
        raise ValueError('Trace does not match the planned model, synthetic chart, profile or arm')
    treatment = _check_requests(events, arm, model, engine, access, progress)
    required = truth[:truth.index(target)+1] if target else truth
    actions = audit['actions']
    delivered = {a['action'] for a in actions if a['evidence_at_answer']}
    refs = {r['reference'] for e in events if e['kind'] == 'observation' and e['action'] in delivered
            for r in e['represented']}
    opened = {e['result']['fhir']['id'] for e in events if e['kind'] == 'tool_result'
              and e['action'] in delivered and e['name'] == 'fhir_read'
              and e['result']['fhir']['resourceType'] == 'Observation'}
    covered = sum('Observation/' + ref in refs for ref in required)
    result = events[-1]['result']
    supported = covered == len(required) and (not target or target in opened)
    return dict(chart=chart, case='{}-{}'.format(*CASES[chart]), arm=arm, limit=engine.profile.limits.actions,
                trace=str(directory.relative_to(directory.parents[1])), status=result['status'],
                stop=audit['stop_reason'], supported=supported if result['status'] == 'completed' else None,
                covered=covered, required=len(required), opened=target in opened if target else None,
                cited=result.get('citations', {}).get('Observation/'+target) if target else None,
                actions=len(actions), calls=audit['model_calls'], reads=sum(a['http_reads'] or 0 for a in actions),
                input_tokens=usage_total(events, 'input_tokens', 'prompt_tokens'),
                output_tokens=usage_total(events, 'output_tokens', 'completion_tokens'),
                snapshot=snapshot, profile=start['profile_sha256'], tools=start['tools_sha256'], **treatment)
