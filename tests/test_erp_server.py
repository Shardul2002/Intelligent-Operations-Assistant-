"""End-to-end check: spawn the erp_sql MCP server over stdio and call it as a client would."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "list_tables", "describe_table", "find_project", "find_material", "find_supplier",
    "get_project", "get_bom", "get_stock", "get_reservations", "get_stock_bulk",
    "get_reservations_bulk", "get_open_pos", "get_po_history", "list_projects", "get_open_pos_bulk",
}


async def _session_calls():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.erp_sql.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool("find_project", {"query": "Alpha"})
            return tools, json.loads(res.content[0].text)


def test_server_lists_tools_and_answers():
    tools, result = asyncio.run(_session_calls())
    assert tools == EXPECTED_TOOLS
    assert result["rows"][0]["project_id"] == "PRJ-1000"
