"""B2 baseline (requirements.md 11.2): a single agent with all available MCP tools in a
plain ReAct loop - no Planner, Reconciler, Composer or Verifier. Measures whether that
structure (B4) earns its keep over a raw tool-using agent (project.md D4).

Wired up so far in SERVERS below: `erp_sql` (P0), `excel_files`, `supply_calc` and `doc_store` (P1), in
vertical-slice order (instructions.md section 2). Add one entry per MCP server as it
is built; nothing else about this loop needs to change.

Known, expected baseline weaknesses (do not "fix" these - they are what B2 measures):
- supply_calc is available but nothing forces its use (no Planner), so the model may still do
  its own arithmetic (contrast with FR-C1; ablation A3 isolates this).
- No Reconciler, so conflicting values are resolved silently, if at all.
- No Verifier, so unsupported claims are not caught.

LLM access goes through a shared OpenAI-compatible client (mrc.baselines.llm_client,
TR-2: thin, swappable interface) rather than a vendor SDK directly, so MODEL comes from
whichever provider LLM_PROVIDER selects (Groq, OpenRouter, ...), not a raw vendor name.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer

MAX_TOOL_CALLS = 25  # NFR-2 hard cap
PROMPT_VERSION = "b2-v1"

SYSTEM_PROMPT = """You are a materials-readiness assistant for an operations leader.
Answer only from tool results - never invent a project, material, quantity or date.
State the verdict (YES / NO / AT RISK / CANNOT DETERMINE), the key numbers you used,
and which tool results they came from. If data is missing or a tool returns an error,
say so rather than guessing. Today's "as_of" date comes from tool results, not from
you; never assume the real calendar date.
"""

# One stdio MCP server per source.
SERVERS: dict[str, StdioServerParameters] = {
    "erp_sql": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.erp_sql.server"]),
    "excel_files": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.excel_files.server"]),
    "supply_calc": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.supply_calc.server"]),
    "doc_store": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.doc_store.server"]),
}


@dataclass
class ToolCallRecord:
    server: str
    tool: str
    args: dict[str, Any]
    result: str


@dataclass
class B2Result:
    """What the run returned. Latency, token counts and retries live in the trace, not here."""

    answer: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    stop_reason: str = ""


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


async def run(question: str, tracer: Tracer) -> B2Result:
    async with AsyncExitStack() as stack:
        with tracer.stage("setup") as setup:
            sessions, oa_tools, tool_index = await _discover_tools(stack)
            setup.done(f"Started {len(sessions)} MCP servers, {len(oa_tools)} tools", detail={"tools": sorted(tool_index)})

        client = llm_client.client()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        calls: list[ToolCallRecord] = []

        with tracer.stage("agent_loop", input={"question": question, "max_llm_rounds": MAX_TOOL_CALLS}) as loop:
            for _ in range(MAX_TOOL_CALLS):
                response = traced_llm.chat(
                    tracer, client, model=llm_client.model(), max_tokens=llm_client.max_tokens(),
                    tools=oa_tools, messages=messages, extra_body=llm_client.extra_body(),
                )
                choice = response.choices[0]
                message = choice.message

                if not message.tool_calls:
                    loop.done(f"Answered after {len(calls)} tool calls",
                              detail={"answer": message.content or "", "stop_reason": choice.finish_reason})
                    return B2Result(answer=message.content or "", tool_calls=calls, stop_reason=choice.finish_reason)

                messages.append({
                    "role": "assistant",
                    "content": message.content,
                    "tool_calls": [tc.model_dump() for tc in message.tool_calls],
                })

                for tc in message.tool_calls:
                    server_name, real_name = tool_index[tc.function.name]
                    args = json.loads(tc.function.arguments or "{}")
                    started = time.perf_counter()
                    result = await sessions[server_name].call_tool(real_name, args)
                    latency = time.perf_counter() - started
                    payload = result.content[0].text if result.content else ""
                    tracer.tool_call(server=server_name, tool=real_name, args=args, result=payload, latency_s=latency)
                    calls.append(ToolCallRecord(server=server_name, tool=real_name, args=args, result=payload))
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": payload})

            loop.done(f"Stopped after {MAX_TOOL_CALLS} LLM rounds without a final answer", decision="budget_exceeded",
                      reason="tool-call budget (NFR-2) used up")
            return B2Result(
                answer="[budget exceeded: stopped after max tool calls without a final answer]",
                tool_calls=calls, stop_reason="budget_exceeded",
            )


def run_sync(question: str, tracer: Tracer) -> B2Result:
    return asyncio.run(run(question, tracer))
