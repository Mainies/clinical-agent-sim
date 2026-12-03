"""Per-consultation MCP connection; stdio in the app, in-memory in unit tests."""
from contextlib import asynccontextmanager
import copy
import json
from pathlib import Path
import sys

from mcp import Client, StdioServerParameters
from jsonschema import Draft202012Validator

from .capabilities import ToolRegistry
from .fhir_access import InfrastructureError, ToolInputError


class ChartTools:
    def __init__(self, client, tools, access, registry, audit_path=None):
        self.registry = registry
        self.client, self.tools, self.access = client, tools, access
        self.audit_path = audit_path

    @property
    def audit(self):
        if self.audit_path is None:
            return self.access.audit
        if not self.audit_path.exists():
            return []
        return [json.loads(line) for line in self.audit_path.read_text().splitlines()]

    async def execute(self, name, arguments, timeout):
        if name not in {t['function']['name'] for t in self.tools}:
            raise ToolInputError('Unknown tool')
        if not isinstance(arguments, dict):
            raise ToolInputError('Tool arguments must be an object')
        self.registry.resolve(name, arguments)
        try:
            # Direct session call: no automatic application-level retry or sampling.
            response = await self.client.session.call_tool(name, arguments, read_timeout_seconds=timeout)
        except Exception as error:
            raise InfrastructureError('MCP tool transport failed') from error
        if response.is_error:
            # Arguments already passed our contract. Unexpected server failures
            # must not become recoverable clinical observations.
            raise InfrastructureError('MCP server failed to execute a validated tool call')
        body = response.structured_content
        if not isinstance(body, dict):
            raise InfrastructureError('MCP tool returned an invalid envelope')
        if 'error' in body:
            error = body['error']
            category = error.get('kind')
            message = error.get('message', 'Chart tool failed')
            if category == 'input':
                raise ToolInputError(message)
            if category == 'budget':
                raise OverflowError(message)
            raise InfrastructureError(message)
        if not isinstance(body.get('result'), dict):
            raise InfrastructureError('MCP tool returned no chart result')
        schema = self.registry.entries[name]['output_schema']
        if not Draft202012Validator(schema).is_valid(body['result']):
            raise InfrastructureError('Invalid chart result schema')
        return body['result']


@asynccontextmanager
async def chart_session(access, log, max_actions, wall_seconds, transport='stdio', registry=None):
    registry = registry or ToolRegistry()
    audit_path = None
    if transport == 'inprocess':
        from .mcp_server import build_server
        server = build_server(access, max_actions, wall_seconds, registry=registry)
    elif transport == 'stdio':
        packet_path = log.directory / 'mcp-packet.public.json'
        packet_path.write_text(json.dumps({
            'bundle': access.public_bundle, 'registry': registry.wire(),
            'snapshot_info': access.snapshot_info,
        }))
        audit_path = packet_path.with_name('mcp-http.jsonl')
        server = StdioServerParameters(command=sys.executable, cwd=str(Path(__file__).resolve().parents[1]),
            args=['-m', 'clinical_sim.mcp_server', '--packet', str(packet_path.resolve()),
                  '--fhir-base', access.base, '--max-actions', str(max_actions),
                  '--wall-seconds', str(wall_seconds)],
            env={'PYTHONUNBUFFERED': '1'})
    else:
        raise ValueError('Unknown MCP transport')
    async with Client(server, read_timeout_seconds=min(20, wall_seconds), cache=None) as client:
        listing = await client.list_tools()
        expected = set(registry.entries)
        if listing.next_cursor or {t.name for t in listing.tools} != expected:
            raise InfrastructureError('MCP server exposed an unexpected tool set')
        tools = [{'type': 'function', 'function': {'name': t.name, 'description': t.description,
                  'parameters': copy.deepcopy(t.input_schema)}} for t in listing.tools]
        log.emit('mcp_connected', transport=transport, tools=[t['function']['name'] for t in tools])
        yield ChartTools(client, tools, access, registry, audit_path)
