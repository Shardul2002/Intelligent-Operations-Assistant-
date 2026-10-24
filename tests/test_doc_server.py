"""End-to-end check: spawn the doc_store MCP server over stdio and call it as a client would."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {"list_versions", "get_clauses", "search_docs", "get_page"}


async def _session_calls():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.doc_store.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool("get_clauses", {"contract_id": "CTR-PRJ-1000", "clause": "2.1", "governing_only": True})
            return tools, json.loads(res.content[0].text)


def test_server_lists_tools_and_answers():
    tools, result = asyncio.run(_session_calls())
    assert tools == EXPECTED_TOOLS
    assert result["rows"][0]["version"] == 2 and "22 November 2026" in result["rows"][0]["text"]
