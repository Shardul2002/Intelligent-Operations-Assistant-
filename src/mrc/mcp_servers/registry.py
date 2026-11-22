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
    "emails": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.emails.server"], env=_ENV),
    "chat_notes": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.chat_notes.server"], env=_ENV),
    "drafts": StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.drafts.server"], env=_ENV),
}
# The baselines (B1 to B3) read only: the one tool that writes, a draft into a sandbox, belongs to the agent (FR-X2).
BASELINE_SERVERS = {name: params for name, params in SERVERS.items() if name != "drafts"}


def with_env(servers: str | tuple[str, ...], **env: str) -> dict[str, StdioServerParameters]:
    """SERVERS with extra environment variables for the named servers (B3 starts the text servers with hybrid search this way)."""
    names = (servers,) if isinstance(servers, str) else servers
    return {**BASELINE_SERVERS, **{n: StdioServerParameters(command=SERVERS[n].command, args=SERVERS[n].args,
                                                           env={**(SERVERS[n].env or {}), **env}) for n in names}}
