"""Trusted declarations. Every chart capability resolves to one scoped gateway operation."""
from dataclasses import dataclass, asdict
import copy
import json
import re

from jsonschema import Draft202012Validator
from .chart_operations import OPERATION_NAMES, VERSION as REVIEW_VERSION
from .review_access import QUERY_LIMIT
from .clinical_views import VIEW_NAMES, VERSION as VIEW_VERSION
from . import observation_search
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
# Keep the original primitives and frozen profiles unchanged. Views are opt-in.
VIEW = tool('clinical_view',
            'Read a page from the selected chart. presentation lists recorded reasons and triage. '
            'documentation lists documents and reports, without bodies. medication_administration '
            'lists individual recorded events, including non-administration. Use fhir_read for the '
            'original. Stable reference order, not chronological. Continue with next_offset.',
            {'view': {'type': 'string', 'enum': list(VIEW_NAMES)},
             'offset': {'type': 'integer', 'minimum': 0, 'default': 0},
             'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10, 'default': 10}}, ['view'])['function']
REVIEW = tool('chart_review',
              'Review recent_documents (dated directory, newest first, use fhir_read for bodies), '
              'medication_review (one row per order with one linked event preview, then unlinked events '
              'showing one per exact display title before repeats for navigation only), '
              'medication_events (all individual administrations including non-administration, '
              'optional order_ref restricts to an exact MedicationRequest/id), '
              'or lab_trends (grouped results, inspect units and times). '
              'Linked counts describe the snapshot. A preview cannot establish the full course. '
              'No link does not prove omission. Search MedicationStatement separately for history. '
              'Optional query matches a literal '
              'substring ignoring case within a title, status, field label or value. It does not search '
              'document bodies. Totals refer to matching rows only. Continue with next_offset and the '
              'same filters. Read the cited sources for details.',
              {**VIEW['parameters']['properties'],
               'view': {'type': 'string', 'enum': list(OPERATION_NAMES)},
               'query': {'type': 'string', 'maxLength': QUERY_LIMIT},
               'order_ref': {'type': 'string', 'pattern': '^MedicationRequest/[A-Za-z0-9.-]{1,64}$'}}, ['view'])['function']
SERIES = {
    'name': observation_search.NAME,
    'description': (
        'Search this snapshot by exact Observation or component code. Use system when known. '
        'Rows are parent records, not individual measurements. Bounds use event time with an '
        'explicit UTC offset, inclusive start and exclusive end by default. Newest first unless '
        'order is asc. Follow next_offset with unchanged filters. Inspect uncertain times without '
        'bounds and uncertain status without status filtering. Check ties, units and comparators.'
    ),
    'parameters': observation_search.PARAMETERS,
}
AVAILABLE = {**PRIMITIVES, 'clinical_view': VIEW, 'chart_review': REVIEW, observation_search.NAME: SERIES}
VIEW_OUTPUT = {
    'type': 'object', 'required': ['http_status', 'view', 'sources'],
    'properties': {
        'http_status': {'const': 200},
        'sources': {'type': 'array', 'items': {'type': 'object', 'required': ['reference', 'version', 'sha256']}},
        'view': {'type': 'object', 'required': ['name', 'version', 'offset', 'total', 'next_offset', 'rows'],
                 'properties': {'name': {'enum': list(VIEW_NAMES)}, 'version': {'const': VIEW_VERSION},
                                'offset': {'type': 'integer'}, 'total': {'type': 'integer'},
                                'next_offset': {'type': ['integer', 'null']},
                                'rows': {'type': 'array', 'maxItems': 10, 'items': {
                                    'type': 'object', 'required': ['ref', 'title', 'fields']}}}},
    },
}
SERIES_OUTPUT = copy.deepcopy(VIEW_OUTPUT)
series_view = SERIES_OUTPUT['properties']['view']
series_view['properties'].update(
    name={'const': observation_search.NAME}, version={'const': observation_search.VERSION},
    query=observation_search.PARAMETERS, order={'enum': ['asc', 'desc']},
    tie_before={'type': 'boolean'}, tie_after={'type': 'boolean'},
    time_uncertain_count={'type': 'integer', 'minimum': 0},
    status_uncertain_count={'type': 'integer', 'minimum': 0})
series_view['required'].extend(('query', 'order', 'tie_before', 'tie_after',
                                'time_uncertain_count', 'status_uncertain_count'))
VIEW_OUTPUT['required'].append('support_receipts')
VIEW_OUTPUT['properties']['support_receipts'] = VIEW_OUTPUT['properties']['sources']
REVIEW_OUTPUT = copy.deepcopy(VIEW_OUTPUT)
REVIEW_OUTPUT['properties']['view']['required'].append('query')
REVIEW_OUTPUT['properties']['view']['properties'].update(
    name={'enum': list(OPERATION_NAMES)}, version={'const': REVIEW_VERSION}, query={'type': 'string'},
    order_ref={'type': 'string'})
VIEW_SCHEMAS = {'clinical_view': VIEW_OUTPUT, 'chart_review': REVIEW_OUTPUT,
                observation_search.NAME: SERIES_OUTPUT}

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


# MCP transports a result or a recoverable error. ToolRegistry.output_schema
# describes the unwrapped result consumed by the harness.
ENVELOPE = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'result': OUTPUT,
        'error': {'type': 'object', 'required': ['kind', 'message'], 'additionalProperties': False,
                  'properties': {'kind': {'enum': ['input', 'budget', 'infrastructure']},
                                 'message': {'type': 'string'}}},
    },
    'oneOf': [{'required': ['result']}, {'required': ['error']}],
}


def envelope(entry):
    return {**ENVELOPE, 'properties': {**ENVELOPE['properties'], 'result': entry['output_schema']}}


def search_parameters(resource_type=None):
    """Describe the available keys. Patient and encounter IDs depend on the active snapshot."""
    names = SEARCH_PARAMS[resource_type] if resource_type else set.union(*SEARCH_PARAMS.values())
    scope = '_id' if resource_type == 'Patient' else 'patient'
    schema = {
        'type': 'object', 'additionalProperties': {'type': 'string'},
        'propertyNames': {'enum': sorted(names)},
        'properties': {'_count': {'type': 'string', 'pattern': '^0*(?:[1-9]|10)$'}},
    }
    if resource_type:
        schema['required'] = [scope]
    else:
        schema['anyOf'] = [{'required': ['patient']}, {'required': ['_id']}]
    return schema


class ToolRegistry:
    """Presets bind existing arguments. They cannot add I/O or bypass patient scope."""
    def __init__(self, enabled=None, presets=(), *, legacy_transcript=False):
        self.legacy_transcript = legacy_transcript
        enabled = tuple(PRIMITIVES) if enabled is None else tuple(enabled)
        self.enabled, self.presets = enabled, tuple(presets)
        # A profile can expose a bound preset alone. Existing additive presets
        # still require either their parent operation or their own explicit name.
        aliases = {item.name for item in self.presets}
        if (not enabled or len(set(enabled)) != len(enabled)
                or not set(enabled) <= (AVAILABLE.keys() | aliases)
                or aliases & AVAILABLE.keys()):
            raise ValueError('Invalid chart tool selection')
        self.entries = {}
        operations = set(enabled) | {item.operation for item in self.presets}
        if VIEW_SCHEMAS.keys() & operations and 'fhir_read' not in enabled:
            raise ValueError('Clinical views require scoped source reads')
        versions = {'clinical_view': VIEW_VERSION, 'chart_review': REVIEW_VERSION, 'fhir_search': '2',
                    observation_search.NAME: observation_search.VERSION}
        defaults = [Preset(n, versions.get(n, '1'),
                           AVAILABLE[n]['description'], n, {}) for n in enabled if n in AVAILABLE]
        for item in defaults + list(self.presets):
            if (not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', item.name)
                    or item.name in self.entries or item.name == 'finish_retrieval'
                    or item.operation not in AVAILABLE
                    or (item.operation not in enabled and item.name not in enabled)
                    or not item.version or not item.description):
                raise ValueError('Invalid capability or disabled dependency')
            schema = copy.deepcopy(AVAILABLE[item.operation]['parameters'])
            if item.operation == 'fhir_search':
                kind = item.fixed.get('resource_type')
                if kind is not None and (not isinstance(kind, str) or kind not in SEARCH_PARAMS):
                    raise ValueError('Invalid preset binding')
                schema['properties']['params'] = search_parameters(kind)
            for key, value in item.fixed.items():
                if key not in schema['properties'] or not Draft202012Validator(schema['properties'][key]).is_valid(value):
                    raise ValueError('Invalid preset binding')
                del schema['properties'][key]
                if key in schema['required']:
                    schema['required'].remove(key)
            output = VIEW_SCHEMAS.get(item.operation, OUTPUT)
            if item.operation in VIEW_SCHEMAS and 'view' in item.fixed and item.operation not in enabled:
                output = copy.deepcopy(output)
                output['properties']['view']['properties']['name'] = {'const': item.fixed['view']}
            self.entries[item.name] = dict(**asdict(item), permissions=['chart.read'],
                                            dependencies=[] if item.name == item.operation else [item.operation],
                                            input_schema=schema, output_schema=output)

    def resolve(self, name, arguments):
        entry = self.entries.get(name)
        if not entry:
            raise ToolInputError('Unknown tool')
        if not Draft202012Validator(entry['input_schema']).is_valid(arguments):
            if name == 'fhir_search':
                # Only reflect a recognised type. Never echo submitted filters or IDs.
                kind = arguments.get('resource_type') if isinstance(arguments, dict) else None
                if not isinstance(kind, str) or kind not in SEARCH_PARAMS:
                    kind = '<supported resource type>'
                scope = '_id' if kind == 'Patient' else 'patient'
                shape = json.dumps(dict(resource_type=kind, params={scope: '<supplied patient ID>'}))
                raise ToolInputError(
                    'Search rejected before execution. This gives no evidence of absence. '
                    'Use exactly resource_type and params. Nest all filters inside params '
                    'and use string values. Replace placeholders with chart values. '
                    'For Patient use _id instead of patient. Expected shape ' + shape
                )
            raise ToolInputError('Tool arguments do not match the declared FHIR contract')
        bound = {**entry['fixed'], **arguments}
        if entry['operation'] == 'fhir_search':
            kind, params = bound['resource_type'], bound['params']
            if params.keys() - SEARCH_PARAMS[kind]:
                raise ToolInputError('Unsupported search parameter for ' + kind)
        return entry['operation'], bound

    def wire(self):
        return {'enabled': self.enabled, 'presets': [asdict(p) for p in self.presets]}

    @classmethod
    def restore(cls, data):
        return cls(data['enabled'], [Preset(**p) for p in data['presets']])
