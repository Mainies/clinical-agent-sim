"""Host-owned configuration and explicit consultation boundaries."""
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import time
from typing import Protocol

from .agent import context_estimate, initial_messages
from .capabilities import PRIMITIVES, Preset, Skill, ToolRegistry
from .fhir_access import InfrastructureError
from .rendering import ObservationRenderer


class ModelProvider(Protocol):
    def complete(self, payload, timeout): ...


class ChartGateway(Protocol):
    expected: dict
    patient_ref: str
    snapshot_info: dict
    public_bundle: dict
    base: str
    audit: list
    def execute(self, name, arguments, timeout): ...


class ToolExecutor(Protocol):
    tools: list
    audit: list
    async def execute(self, name, arguments, timeout): ...


class RunRecorder(Protocol):
    directory: Path
    def emit(self, kind, **data): ...
    def finish(self, **result): ...


class AgentPolicy(Protocol):
    name: str
    version: str
    async def decide(self, messages, tools, complete, final): ...


class SerialPolicy:
    """One native tool choice or answer per decision. No access to the gateway."""
    name, version = 'serial', '1'

    async def decide(self, messages, tools, complete, final):
        return await complete(messages)


@dataclass(frozen=True)
class Limits:
    actions: int = 8
    retrieval_output: int = 512
    final_output: int = 1024
    wall_seconds: float = 180
    context_initial: int = 32768
    context_max: int = 65536

    def __post_init__(self):
        for key, value in asdict(self).items():
            if key == 'wall_seconds':
                if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                    raise ValueError('Invalid wall time')
            elif type(value) is not int or value < (0 if key == 'actions' else 1):
                raise ValueError('Invalid limit ' + key)
        if self.context_initial > self.context_max:
            raise ValueError('Initial context exceeds maximum')


@dataclass(frozen=True)
class Profile:
    version: int = 1
    policy: str = 'serial'
    renderer: str = 'raw_fhir'
    chart_index: bool = False
    context_strategy: str = 'reserve_final'
    limits: Limits = Limits()
    tools: tuple = tuple(PRIMITIVES)
    presets: tuple = ()
    skills: tuple = ()
    model: str = ''
    accounting: str = 'bytes'
    memory: str = 'off'

    def __post_init__(self):
        if type(self.version) is not int or self.version != 1 or type(self.chart_index) is not bool or not isinstance(self.model, str):
            raise ValueError('Invalid consultation profile')
        if self.context_strategy not in ('legacy', 'reserve_final'):
            raise ValueError('Unknown context strategy')
        if self.accounting not in ('bytes', 'usage'):
            raise ValueError('Unknown context accounting')
        if self.memory not in ('off', 'coverage', 'mask'):
            raise ValueError('Unknown memory mode')
        ObservationRenderer(self.renderer)
        registry = self.registry()
        seen = set()
        for skill in self.skills:
            if (not skill.name or skill.name in seen or not skill.version or not skill.instruction
                    or not set(skill.requires) <= registry.entries.keys()):
                raise ValueError('Invalid skill or disabled requirement')
            seen.add(skill.name)

    @property
    def legacy_transcript(self):
        return (self.renderer == 'raw_fhir' and self.context_strategy == 'legacy' and self.memory == 'off'
                and self.tools == tuple(PRIMITIVES) and not (self.chart_index or self.presets or self.skills))

    def registry(self):
        return ToolRegistry(self.tools, self.presets, legacy_transcript=self.legacy_transcript)

    def configure(self, config):
        return replace(config, model=self.model) if self.model else config

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text())
        if 'version' not in data:
            raise ValueError('Missing consultation profile version')
        data['limits'] = Limits(**data.get('limits', {}))
        data['tools'] = tuple(data.get('tools', PRIMITIVES))
        data['presets'] = tuple(Preset(**p) for p in data.get('presets', []))
        data['skills'] = tuple(Skill(**s) for s in data.get('skills', []))
        return cls(**data)

    def messages(self, access, question):
        messages = initial_messages(access, question, self.limits.actions, compact=self.renderer == 'compact',
                                    enabled=None if self.legacy_transcript else self.tools,
                                    chart_index=self.chart_index)
        if 'clinical_view' in self.tools:
            messages[0]['content'] += (
                '\nclinical_view gives the same source-linked directories as the clinician chart. '
                'For presentation check triage and recorded reasons. Documentation is an index only. '
                'Read a source before describing its contents. Administration events differ from orders. '
                'Keep recorded event text distinct from FHIR status. Follow next_offset for more rows. '
                'An empty view means no matching rows in this snapshot, not clinical absence.')
        if self.renderer == 'clinical_list':
            messages[0]['content'] += ('\nSearch pages include source-linked clinical lists. Cite the underlying '
                                       'records and check their status, timing and qualifiers.')
            if 'fhir_read' in self.tools:
                messages[0]['content'] += ' Use fhir_read for the full record when details matter.'
        if self.memory != 'off':
            messages[0]['content'] += (
                '\nCoverage headers describe only what was fetched for that query. Within this question, '
                'repeat an exact request to recall its result for one retrieval attempt. Page links from '
                'previous questions expire. Run a new search to continue those results.'
            )
            if self.memory == 'mask':
                messages[0]['content'] += ' Masked content is unavailable as evidence until recalled.'
        for skill in self.skills:
            messages[0]['content'] += f'\n{skill.name} v{skill.version}\n{skill.instruction}'
        return messages


class BudgetController:
    basis = 'bytes'

    def __init__(self, limits, estimate=context_estimate, label='utf8_bytes_plus_1024_v1'):
        self.limits, self.estimate, self.label = limits, estimate, label
        self.started = time.monotonic()
        self.capacity = limits.context_initial

    def remaining(self):
        seconds = self.limits.wall_seconds - (time.monotonic() - self.started)
        if seconds <= 0:
            raise InfrastructureError('Run exceeded wall-time limit')
        return seconds

    def record_usage(self, usage):
        """The fixed estimate deliberately ignores previous provider usage."""

    def size(self, messages, tools):
        return self.estimate(messages, tools) + max(self.limits.final_output, self.limits.retrieval_output)

    def after_observation(self, messages, tools, final_prompt, actions, strategy):
        # Preserve the historic allowance and overflow route for reproducibility.
        if strategy == 'legacy':
            final_size = self.estimate(messages, []) + self.limits.final_output + 1024
        else:
            final_size = self.size(messages + [final_prompt], [])
        if final_size > self.limits.context_max:
            return 'observation_withheld'
        if actions >= self.limits.actions:
            return 'action_limit'
        if strategy == 'reserve_final' and self.size(messages, tools) > self.limits.context_max:
            return 'context_limit'
        return None

    def reserve(self, messages, tools, log):
        return self._admit(self.size(messages, tools), log)

    def reserve_wire(self, payload, estimate, log):
        # Account for provider wrappers added after internal message estimation.
        # Custom estimators may use a different unit and own that conversion.
        size = len(json.dumps(payload, ensure_ascii=False).encode())
        if self.estimate is context_estimate:
            reserve = max(self.limits.final_output, self.limits.retrieval_output)
            estimate = self._admit(max(estimate, size + 1024 + reserve), log)
        return estimate, size

    def _admit(self, size, log):
        if size > self.limits.context_max:
            raise OverflowError('Context budget exceeded. No history was truncated')
        if size > self.capacity:
            self.capacity = self.limits.context_max
            if log is not None:
                log.emit('context_growth', capacity=self.capacity, estimated_context=size)
        return size


def _encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def _request_parts(payload):
    """Freeze fields separately so replacing equal-length content still costs bytes.

    Both API shapes append messages to a list. Include the JSON separators and
    envelope fields, including provider instructions, tool schemas and wrappers.
    """
    parts = {}
    for key, value in payload.items():
        if key in ('messages', 'input') and isinstance(value, list):
            for i, item in enumerate(value):
                parts[key, i] = _encoded(item) + b', '
            value = []
        parts[key] = _encoded({key: value}) + b', '
    return parts


def _predict(tokens, previous, current, full_size):
    changed = sum(len(value) for key, value in current.items() if previous.get(key) != value)
    # After replacement (e.g. masking), start from the entire new request if
    # tighter. For append-only growth never discount a measured input count.
    if full_size < tokens + changed and any(current.get(k) != v for k, v in previous.items()):
        return full_size, 'bytes'
    return tokens + changed, 'provider_usage'


class UsageBudgetController(BudgetController):
    """Estimate one request ahead using the last confirmed provider input count.

    Keep separate logical and prepared snapshots. The graph checks the former
    before accepting a tool result, then checks the actual wire shape before
    sending. Both include a framing allowance and reserve space for synthesis.
    This remains an estimate across model templates and tokenizers.
    """

    def __init__(self, limits):
        super().__init__(limits, self._estimate_input, 'provider_input_plus_changed_utf8_bytes_plus_1024_v1')
        self._anchor = self._pending = None

    def _estimate_input(self, messages, tools):
        if self._anchor is None:
            return context_estimate(messages, tools)
        tokens, logical, _ = self._anchor
        current = _request_parts(dict(messages=messages, tools=tools))
        size, _ = _predict(tokens, logical, current, len(_encoded(dict(messages=messages, tools=tools))))
        return size + 1024

    def reserve(self, messages, tools, log):
        self._pending = None
        self._logical = _request_parts(dict(messages=messages, tools=tools))
        return super().reserve(messages, tools, log)

    def reserve_wire(self, payload, estimate, log):
        wire = _request_parts(payload)
        size = len(_encoded(payload))
        self.basis = 'bytes'
        predicted = size
        if self._anchor is not None:
            tokens, _, previous = self._anchor
            predicted, self.basis = _predict(tokens, previous, wire, size)
        reserve = max(self.limits.final_output, self.limits.retrieval_output)
        admitted = self._admit(max(estimate, predicted + 1024 + reserve), log)
        self._pending = self._logical, wire
        return admitted, size

    def record_usage(self, usage):
        pending, self._pending = self._pending, None
        self._anchor = None
        if pending is None or not isinstance(usage, dict):
            return
        tokens = usage.get('input_tokens', usage.get('prompt_tokens'))
        if type(tokens) is int and tokens > 0:
            self._anchor = (tokens, *pending)
