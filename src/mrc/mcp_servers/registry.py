"""The MCP servers and how to start them (stdio). One place, used by the baselines and the agent."""

from __future__ import annotations

import sys

from mcp import StdioServerParameters

# numpy's BLAS reserves memory per CPU thread at import; these servers read small files, so one thread is plenty and a
# memory-tight machine can still start all four (otherwise excel_files exits with "OpenBLAS ... Memory allocation failed").
_ENV = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}

SERVERS: dict[str, StdioServerParameters] = {
    "erp_sql": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.erp_sql.server"], env=_ENV),
    "excel_files": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.excel_files.server"], env=_ENV),
    "supply_calc": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.supply_calc.server"], env=_ENV),
    "doc_store": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.doc_store.server"], env=_ENV),
}


def with_env(server: str, **env: str) -> dict[str, StdioServerParameters]:
    """SERVERS with extra environment variables for one server (B3 starts doc_store with hybrid search this way)."""
    base = SERVERS[server]
    return {**SERVERS, server: StdioServerParameters(command=base.command, args=base.args, env={**(base.env or {}), **env})}
