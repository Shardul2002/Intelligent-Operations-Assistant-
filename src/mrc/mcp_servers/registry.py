"""The MCP servers and how to start them (stdio). One place, used by the baselines and the agent."""

from __future__ import annotations

import sys

from mcp import StdioServerParameters

SERVERS: dict[str, StdioServerParameters] = {
    "erp_sql": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.erp_sql.server"]),
    "excel_files": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.excel_files.server"]),
    "supply_calc": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.supply_calc.server"]),
    "doc_store": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.doc_store.server"]),
}
