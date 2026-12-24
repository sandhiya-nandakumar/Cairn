"""The same read-only tools over MCP (stdio), for use from any MCP client: `python -m cairn.mcp_server`.

Calls go through the same Gateway as Cairn's own agents, so the allow-list, timeout, masking and audit log all apply.
"""
from __future__ import annotations

import asyncio

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool, ToolAnnotations

from .sanitizer import wrap_untrusted
from .service import Service
from .state import dumps
from .tools import REGISTRY, Gateway


def build(service: Service):
    async def quiet(*_): ...
    gw = Gateway(service.box, service.state, "MCP", "mcp", quiet, service.s.tool_timeout_s)

    async def list_tools() -> list[Tool]:
        return [Tool(name=n, description=d, inputSchema=m.model_json_schema(), annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False)) for n, (m, d) in REGISTRY.items()]

    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        ev = await gw.call("mcp-client", name, **arguments)
        return [TextContent(type="text", text="\n".join(wrap_untrusted(e.tool, e.id, dumps({"title": e.title, "service": e.service, "ts": e.ts, **e.data})) for e in ev) or "Nothing found.")]
    return list_tools, call_tool


async def main():
    server = Server("cairn")
    list_tools, call_tool = build(Service())
    server.list_tools()(list_tools)
    server.call_tool()(call_tool)
    async with stdio_server() as (r, w): await server.run(r, w, server.create_initialization_options())


if __name__ == "__main__": asyncio.run(main())
