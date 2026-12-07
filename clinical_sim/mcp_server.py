"""One fixed chart exposed through read-only MCP tools over stdio.

Run configuration comes from the trusted host, never from model tool arguments.
No model credentials, private reference files or general filesystem tools.
"""
import argparse
import asyncio
import json
from pathlib import Path
import threading
import time

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp_types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations

from .capabilities import ToolRegistry, envelope
from .fhir_access import FhirAccess, InfrastructureError, ToolInputError


def build_server(access, max_actions=8, wall_seconds=180, audit_path=None, registry=None):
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

    # Publish the registry directly. Inferring schemas from Python signatures
    # loses the resource enum and permits arguments the gateway would reject.
    tools = {name: Tool(name=name, description=entry['description'],
                        input_schema=entry['input_schema'], output_schema=envelope(entry), annotations=annotations)
             for name, entry in registry.entries.items()}

    async def list_tools(ctx, params):
        return ListToolsResult(tools=list(tools.values()))

    async def call_tool(ctx, params):
        body = execute(params.name, params.arguments or {})
        return CallToolResult(structured_content=body,
                              content=[TextContent(type='text', text=json.dumps(body, ensure_ascii=False))])

    return Server('clinical-chart', version='1.1.0', on_list_tools=list_tools, on_call_tool=call_tool,
                  get_tool_input_schema=lambda name: tools[name].input_schema if name in tools else None)


async def run_stdio(server):
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packet', type=Path, required=True)
    parser.add_argument('--fhir-base', required=True)
    parser.add_argument('--max-actions', type=int, default=8)
    parser.add_argument('--wall-seconds', type=float, default=180)
    args = parser.parse_args()
    packet = json.loads(args.packet.read_text())
    access = FhirAccess(packet['bundle'], args.fhir_base, snapshot_info=packet['snapshot_info'])
    server = build_server(access, args.max_actions, args.wall_seconds,
                          args.packet.with_name('mcp-http.jsonl'), ToolRegistry.restore(packet['registry']))
    asyncio.run(run_stdio(server))


if __name__ == '__main__':
    main()
