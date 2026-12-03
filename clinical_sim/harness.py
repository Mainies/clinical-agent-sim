"""Host-owned configuration and explicit consultation boundaries."""
from collections import Counter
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

    def __post_init__(self):
        if type(self.version) is not int or self.version != 1 or type(self.chart_index) is not bool or not isinstance(self.model, str):
            raise ValueError('Invalid consultation profile')
        if self.context_strategy not in ('legacy', 'reserve_final'):
            raise ValueError('Unknown context strategy')
        ObservationRenderer(self.renderer)
        registry = self.registry()
        seen = set()
        for skill in self.skills:
            if (not skill.name or skill.name in seen or not skill.version or not skill.instruction
                    or not set(skill.requires) <= registry.entries.keys()):
                raise ValueError('Invalid skill or disabled requirement')
            seen.add(skill.name)

    def registry(self):
        return ToolRegistry(self.tools, self.presets)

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
        messages = initial_messages(access, question, self.limits.actions, compact=self.renderer == 'compact')
        if self.chart_index:
            counts = Counter(r['resourceType'] for r in access.expected.values())
            messages[1]['content'] = 'Snapshot resource counts ' + json.dumps(counts, sort_keys=True) + '\n' + messages[1]['content']
        for skill in self.skills:
            messages[0]['content'] += f'\n{skill.name} v{skill.version}\n{skill.instruction}'
        return messages


class BudgetController:
    def __init__(self, limits, estimate=context_estimate, label='utf8_bytes_plus_1024_v1'):
        self.limits, self.estimate, self.label = limits, estimate, label
        self.started = time.monotonic()
        self.capacity = limits.context_initial

    def remaining(self):
        seconds = self.limits.wall_seconds - (time.monotonic() - self.started)
        if seconds <= 0:
            raise InfrastructureError('Run exceeded wall-time limit')
        return seconds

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
        size = self.size(messages, tools)
        if size > self.limits.context_max:
            raise OverflowError('Context budget exceeded. No history was truncated')
        if size > self.capacity:
            self.capacity = self.limits.context_max
            log.emit('context_growth', capacity=self.capacity, estimated_context=size)
        return size
