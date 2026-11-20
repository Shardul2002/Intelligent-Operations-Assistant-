"""One connection per MCP server for the whole query, with a shared tool-call budget and tracing."""

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import stdio_client

from mrc.mcp_servers.registry import SERVERS
from mrc.tracing.tracer import Tracer


class BudgetExceeded(Exception):
    """The query used up its tool-call budget (FR-P5)."""


class McpPool:
    def __init__(self, max_tool_calls: int) -> None:
        self.max_tool_calls = max_tool_calls
        self.calls = 0
        self._stack = AsyncExitStack()
        self._sessions: dict[str, ClientSession] = {}
        self._tools: dict[str, list[Any]] = {}
        self._guides: dict[str, str] = {}

    async def __aenter__(self) -> "McpPool":
        await self._stack.__aenter__()
        for name, params in SERVERS.items():
            read, write = await self._stack.enter_async_context(stdio_client(params))
            session = await self._stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self._sessions[name] = session
            self._tools[name] = (await session.list_tools()).tools
            for resource in (await session.list_resources()).resources:  # each server's data guide: guide://<server>
                if str(resource.uri).startswith("guide://"):
                    self._guides[name] = (await session.read_resource(resource.uri)).contents[0].text
        return self

    def guides(self) -> dict[str, str]:
        """server -> its data guide (what the source contains), as published by the server itself."""
        return dict(self._guides)

    async def __aexit__(self, *exc: Any) -> None:
        await self._stack.__aexit__(*exc)

    def sources(self) -> list[str]:
        return sorted(self._tools)

    def catalog(self) -> dict[str, list[str]]:
        """server -> ['tool: first line of its description'], what the Planner is told exists."""
        return {s: [f"{t.name}: {(t.description or '').strip().splitlines()[0]}" for t in tools]
                for s, tools in self._tools.items()}

    def tool_names(self, server: str) -> set[str]:
        return {t.name for t in self._tools[server]}

    def openai_tools(self, server: str) -> list[dict[str, Any]]:
        """One server's tools in OpenAI function format. A worker only ever sees its own server's tools."""
        return [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                   "parameters": t.inputSchema}} for t in self._tools[server]]

    def agent_tools(self, servers: set[str] | None = None) -> list[dict[str, Any]]:
        """The tools of `servers` (all if None) in one OpenAI-format list, named '<server>__<tool>' so servers cannot collide."""
        return [{"type": "function", "function": {"name": f"{s}__{t.name}", "description": t.description or "",
                                                   "parameters": t.inputSchema}}
                for s, tools in self._tools.items() if servers is None or s in servers for t in tools]

    def resolve(self, qualified: str) -> tuple[str, str] | None:
        """'<server>__<tool>' -> (server, tool), or None if no such tool exists."""
        server, _, tool = qualified.partition("__")
        return (server, tool) if server in self._tools and tool in self.tool_names(server) else None

    async def call(self, tracer: Tracer, server: str, tool: str, args: dict[str, Any]) -> tuple[str, str]:
        """Call a tool, trace it, return (result text, trace span). Raises BudgetExceeded past the budget."""
        if self.calls >= self.max_tool_calls:
            raise BudgetExceeded(f"tool-call budget of {self.max_tool_calls} used up")
        self.calls += 1
        started = time.perf_counter()
        result = await self._sessions[server].call_tool(tool, args)
        payload = result.content[0].text if result.content else ""
        span = tracer.tool_call(server=server, tool=tool, args=args, result=payload,
                                latency_s=time.perf_counter() - started)
        return payload, span
