"""End-to-end check: spawn the excel_files MCP server over stdio and call it as a client would."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {"list_workbooks", "get_sheet_metadata", "profile_sheet", "read_table", "search_cells"}


async def _session_calls():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.excel_files.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool(
                "read_table", {"workbook": "stores_stock_STORE-A", "material_ids": ["MAT-0211"]},
            )
            return tools, json.loads(res.content[0].text)


def test_server_lists_tools_and_answers():
    tools, result = asyncio.run(_session_calls())
    assert tools == EXPECTED_TOOLS
    assert result["rows"][0]["on_hand"] == 310.0
    assert result["warnings"]
