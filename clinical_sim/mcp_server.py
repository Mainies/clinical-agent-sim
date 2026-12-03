"""One fixed chart exposed through read-only MCP tools over stdio.

Run configuration comes from the trusted host, never from model tool arguments.
No model credentials, private reference files or general filesystem tools.
"""
import argparse
import json
from pathlib import Path
import threading
import time

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

import inspect
from .capabilities import ToolRegistry
from .fhir_access import FhirAccess, InfrastructureError, ToolInputError


def build_server(access, max_actions=8, wall_seconds=180, audit_path=None, registry=None):
    server = MCPServer('clinical-chart', version='1.0.0', log_level='ERROR')
    lock = threading.Lock()
    deadline = time.monotonic() + wall_seconds
    attempts = 0
    registry = registry or ToolRegistry()
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                  idempotent_hint=True, open_world_hint=False)

    def execute(name, arguments):
        nonlocal attempts
        with lock:
            remaining = deadline - time.monotonic()
            if attempts >= max_actions or remaining <= 0:
                return {'error': {'kind': 'budget', 'message': 'Chart session budget exhausted'}}
            attempts += 1
            start = len(access.audit)
            try:
                operation, bound = registry.resolve(name, arguments)
                return {'result': access.execute(operation, bound, timeout=min(20, remaining))}
            except ToolInputError as error:
                return {'error': {'kind': 'input', 'message': str(error)}}
            except InfrastructureError as error:
                return {'error': {'kind': 'infrastructure', 'message': str(error)}}
            finally:
                # The HTTP audit is host-only, never part of the MCP tool result.
                if audit_path:
                    with Path(audit_path).open('a') as output:
                        for event in access.audit[start:]:
                            output.write(json.dumps(event) + '\n')

    def expose(name, entry):
        # MCP derives its wire schema from the signature. Only the two supported
        # argument shapes are needed for the scoped primitives and their presets.
        def invoke(**kwargs) -> dict[str, object]:
            return execute(name, kwargs)
        invoke.__name__ = name
        types = {'string': str, 'object': dict[str, str]}
        invoke.__signature__ = inspect.Signature([
            inspect.Parameter(key, inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=types[prop['type']])
            for key, prop in entry['input_schema']['properties'].items()
        ], return_annotation=dict[str, object])
        server.tool(description=entry['description'], annotations=annotations, structured_output=True)(invoke)

    for name, entry in registry.entries.items():
        expose(name, entry)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packet', type=Path, required=True)
    parser.add_argument('--fhir-base', required=True)
    parser.add_argument('--max-actions', type=int, default=8)
    parser.add_argument('--wall-seconds', type=float, default=180)
    args = parser.parse_args()
    packet = json.loads(args.packet.read_text())
    access = FhirAccess(packet['bundle'], args.fhir_base, snapshot_info=packet['snapshot_info'])
    build_server(access, args.max_actions, args.wall_seconds,
                 args.packet.with_name('mcp-http.jsonl'), ToolRegistry.restore(packet['registry'])).run(transport='stdio')


if __name__ == '__main__':
    main()
