"""In-process MCP transport for the isolated Chen benchmark, never the clinical EHR."""

import json
from contextlib import contextmanager
from copy import deepcopy


def project(schemas, flat):
    """Remove only the search_params wrapper. Keep every required clinical field."""
    result = deepcopy(schemas)
    if flat:
        for item in result:
            params = item["function"]["parameters"]
            props = params["properties"]
            if "search_params" not in props:
                continue
            ref = props.pop("search_params")["$ref"]
            nested = params["$defs"].pop(ref.removeprefix("#/$defs/"))
            if props.keys() & nested["properties"].keys():
                raise ValueError("Ambiguous flattened search")
            props.update(nested["properties"])
            params["required"].remove("search_params")
            params["required"].extend(nested["required"])
            if not params["$defs"]:
                del params["$defs"]
    return result


def canonical(name, args, flat):
    if flat and name in {
        "fhir_observation_search",
        "fhir_condition_search",
        "fhir_procedure_search",
    }:
        if not isinstance(args, dict) or "search_params" in args:
            raise ValueError("Expected flat search arguments")
        return {
            "explanation": args["explanation"],
            "search_params": {k: v for k, v in args.items() if k != "explanation"},
        }
    return args


def execute(tools, calculate, name, args, flat=False):
    """Both transports use exactly the same validator and execution semantics."""
    try:
        bound = canonical(name, args, flat)
        if name == "calculator":
            return {"result": calculate(**bound), "arguments": bound}
        inputs = tools[name].input_schema.model_validate(bound)
    except (KeyError, ValueError, TypeError, ArithmeticError, SyntaxError) as exc:
        return {"invalid": type(exc).__name__}
    return {"result": tools[name](inputs), "arguments": bound}


@contextmanager
def session(tools, calculate, schemas, flat):
    from anyio.from_thread import start_blocking_portal
    from mcp import Client
    from mcp.server import Server
    from mcp_types import CallToolResult, ListToolsResult, TextContent, Tool

    advertised = project(schemas, flat)
    catalog = [
        Tool(name=f["name"], description=f["description"], input_schema=f["parameters"])
        for f in (s["function"] for s in advertised)
    ]

    async def listing(ctx, params):
        return ListToolsResult(tools=catalog)

    async def dispatch(ctx, params):
        # Use the same pinned Pydantic validators as direct dispatch. The reply
        # envelope stays in the harness. Only the tool result reaches the model.
        body = execute(tools, calculate, params.name, params.arguments or {}, flat)
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(body))])

    server = Server(
        "medagentbench", version="1", on_list_tools=listing, on_call_tool=dispatch
    )
    with start_blocking_portal() as portal, portal.wrap_async_context_manager(
        Client(server, cache=None, read_timeout_seconds=60)
    ) as client:
        found = portal.call(client.list_tools)
        if found.next_cursor or list(found.tools) != catalog:
            raise RuntimeError(
                "MCP tool discovery differs from the benchmark contract"
            )
        # Preserve provider-specific strict flags and original tool ordering.
        for entry, tool in zip(advertised, found.tools, strict=True):
            entry["function"].update(
                name=tool.name,
                description=tool.description,
                parameters=tool.input_schema,
            )

        def call(name, args):
            if not isinstance(args, dict) or name not in {*tools, "calculator"}:
                return {"invalid": "InvalidToolCall"}
            reply = portal.call(client.session.call_tool, name, args)
            if reply.is_error or len(reply.content) != 1:
                raise RuntimeError("MCP dispatch failed")
            return json.loads(reply.content[0].text)

        yield advertised, call
