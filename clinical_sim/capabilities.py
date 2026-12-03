"""Trusted declarations. Every chart capability resolves to one scoped gateway operation."""
from dataclasses import dataclass, asdict
import copy
import re

from jsonschema import Draft202012Validator
from .fhir_access import SEARCH_PARAMS, ToolInputError

def tool(name, description, properties, required=()):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}}}


TOOLS = [
    tool("fhir_capabilities", "GET the R4 server CapabilityStatement. This can be large; the API guide already lists this pilot's allowed calls.", {}),
    tool("fhir_search", "GET a FHIR resource-type search. Use patient=<provided patient ID>, or _id for Patient. Each page is one action. No includes/chained queries.",
         {"resource_type": {"type": "string", "enum": list(SEARCH_PARAMS)},
          "params": {"type": "object", "additionalProperties": {"type": "string"}}}, ["resource_type", "params"]),
    tool("fhir_read", "GET one resource from this case. IDs come from FHIR search results.",
         {"resource_type": {"type": "string"}, "id": {"type": "string"}}, ["resource_type", "id"]),
    tool("fhir_next_page", "GET an exact next-page URL previously returned in this run.",
         {"url": {"type": "string"}}, ["url"]),
    tool("finish_retrieval", "Finish retrieving evidence and proceed to the reserved final-answer call. This does not call FHIR.", {}),
]

PRIMITIVES = {t['function']['name']: t['function'] for t in TOOLS[:-1]}
FINISH = TOOLS[-1]
OUTPUT = {'type': 'object', 'required': ['fhir', 'http_status', 'decoded_attachments'],
          'properties': {'fhir': {'type': 'object'}, 'http_status': {'type': 'integer'},
                         'decoded_attachments': {'type': 'array'}}}


@dataclass(frozen=True)
class Preset:
    name: str
    version: str
    description: str
    operation: str
    fixed: dict


@dataclass(frozen=True)
class Skill:
    name: str
    version: str
    instruction: str
    requires: tuple = ()


class ToolRegistry:
    """Presets bind existing arguments. They cannot add I/O or bypass patient scope."""
    def __init__(self, enabled=None, presets=()):
        enabled = tuple(PRIMITIVES) if enabled is None else tuple(enabled)
        if not enabled or len(set(enabled)) != len(enabled) or not set(enabled) <= PRIMITIVES.keys():
            raise ValueError('Invalid chart tool selection')
        self.enabled, self.presets = enabled, tuple(presets)
        self.entries = {}
        defaults = [Preset(n, '1', PRIMITIVES[n]['description'], n, {}) for n in enabled]
        for item in defaults + list(presets):
            if (not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', item.name)
                    or item.name in self.entries or item.name == 'finish_retrieval'
                    or item.operation not in enabled or not item.version or not item.description):
                raise ValueError('Invalid capability or disabled dependency')
            schema = copy.deepcopy(PRIMITIVES[item.operation]['parameters'])
            for key, value in item.fixed.items():
                if key not in schema['properties'] or not Draft202012Validator(schema['properties'][key]).is_valid(value):
                    raise ValueError('Invalid preset binding')
                del schema['properties'][key]
                schema['required'].remove(key)
            self.entries[item.name] = dict(**asdict(item), permissions=['chart.read'],
                                            dependencies=[] if item.name == item.operation else [item.operation],
                                            input_schema=schema, output_schema=OUTPUT)

    def resolve(self, name, arguments):
        entry = self.entries.get(name)
        if not entry:
            raise ToolInputError('Unknown tool')
        if not Draft202012Validator(entry['input_schema']).is_valid(arguments):
            raise ToolInputError('Tool arguments do not match the declared FHIR contract')
        return entry['operation'], {**entry['fixed'], **arguments}

    def wire(self):
        return {'enabled': self.enabled, 'presets': [asdict(p) for p in self.presets]}

    @classmethod
    def restore(cls, data):
        return cls(data['enabled'], [Preset(**p) for p in data['presets']])
