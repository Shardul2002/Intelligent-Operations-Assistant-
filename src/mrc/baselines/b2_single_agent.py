"""B2 baseline (requirements.md 11.2): a single agent with all available MCP tools in a
plain ReAct loop - no Planner, Reconciler, Composer or Verifier. Measures whether that
structure (B4) earns its keep over a raw tool-using agent (project.md D4).

P0 scope: only `erp_sql` is wired up in SERVERS below (instructions.md section 2,
vertical-slice order). Add one entry per MCP server as it is built; nothing else
about this loop needs to change.

Known, expected baseline weaknesses (do not "fix" these - they are what B2 measures):
- No supply_calc yet, so the model does its own arithmetic (contrast with FR-C1).
- No Reconciler, so conflicting values are resolved silently, if at all.
- No Verifier, so unsupported claims are not caught.

LLM access goes through OpenRouter's OpenAI-compatible API (TR-2: thin, swappable
interface) rather than a vendor SDK directly, so MODEL is an OpenRouter model id
(e.g. "anthropic/claude-sonnet-5"), not a raw Anthropic model name.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import OpenAI

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-5")  # TR-2: record in every trace
MAX_TOOL_CALLS = 25  # NFR-2 hard cap
MAX_TOKENS = 600  # most turns are a short tool call; the final answer is capped ~150 words (FR-O2)

SYSTEM_PROMPT = """You are a materials-readiness assistant for an operations leader.
Answer only from tool results - never invent a project, material, quantity or date.
State the verdict (YES / NO / AT RISK / CANNOT DETERMINE), the key numbers you used,
and which tool results they came from. If data is missing or a tool returns an error,
say so rather than guessing. Today's "as_of" date comes from tool results, not from
you; never assume the real calendar date.
"""

# One stdio MCP server per source. P0: just erp_sql.
SERVERS: dict[str, StdioServerParameters] = {
    "erp_sql": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.erp_sql.server"]),
}


@dataclass
class ToolCallRecord:
    server: str
    tool: str
    args: dict[str, Any]
    result: str


@dataclass
class B2Result:
    answer: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    stop_reason: str = ""


def _client() -> OpenAI:
    return OpenAI(base_url=OPENROUTER_BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"])


async def _discover_tools(
    stack: AsyncExitStack,
) -> tuple[dict[str, ClientSession], list[dict[str, Any]], dict[str, tuple[str, str]]]:
    """Start every configured MCP server and build one flat OpenAI-style tool catalogue.

    Tool names are qualified as "<server>__<tool>" so servers can never collide.
    Returns (sessions by server name, tools in OpenAI function-calling format,
    qualified name -> (server, real tool name)).
    """
    sessions: dict[str, ClientSession] = {}
    oa_tools: list[dict[str, Any]] = []
    tool_index: dict[str, tuple[str, str]] = {}

    for server_name, params in SERVERS.items():
        read, write = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        sessions[server_name] = session

        listed = await session.list_tools()
        for t in listed.tools:
            qualified = f"{server_name}__{t.name}"
            tool_index[qualified] = (server_name, t.name)
            oa_tools.append({
                "type": "function",
                "function": {
                    "name": qualified,
                    "description": t.description or "",
                    "parameters": t.inputSchema,
                },
            })

    return sessions, oa_tools, tool_index


async def run(question: str) -> B2Result:
    async with AsyncExitStack() as stack:
        sessions, oa_tools, tool_index = await _discover_tools(stack)

        client = _client()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        calls: list[ToolCallRecord] = []

        for _ in range(MAX_TOOL_CALLS):
            response = client.chat.completions.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                tools=oa_tools,
                messages=messages,
            )
            choice = response.choices[0]
            message = choice.message

            if not message.tool_calls:
                return B2Result(answer=message.content or "", tool_calls=calls, stop_reason=choice.finish_reason)

            messages.append({
                "role": "assistant",
                "content": message.content,
                "tool_calls": [tc.model_dump() for tc in message.tool_calls],
            })

            for tc in message.tool_calls:
                server_name, real_name = tool_index[tc.function.name]
                args = json.loads(tc.function.arguments or "{}")
                result = await sessions[server_name].call_tool(real_name, args)
                payload = result.content[0].text if result.content else ""
                calls.append(ToolCallRecord(server=server_name, tool=real_name, args=args, result=payload))
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": payload})

        return B2Result(
            answer="[budget exceeded: stopped after max tool calls without a final answer]",
            tool_calls=calls,
            stop_reason="budget_exceeded",
        )


def run_sync(question: str) -> B2Result:
    return asyncio.run(run(question))
