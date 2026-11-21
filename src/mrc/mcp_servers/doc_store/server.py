"""doc_store MCP server (stdio). Read-only typed tools over the contract documents.

Run:  python -m mrc.mcp_servers.doc_store.server
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.doc_store import queries

mcp = FastMCP("doc_store")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://doc_store")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def list_versions(contract_id: str) -> dict[str, Any]:
    """Versions of a customer contract (original and amendments) with effective dates, which clauses
    each amendment supersedes, and whether it is in force or pending. contract_id like 'CTR-PRJ-1000'
    (a project id 'PRJ-1000' also works). Call this FIRST for any contract question: the original
    document alone may be out of date."""
    return queries.list_versions(contract_id)


@mcp.tool()
def get_clauses(
    contract_id: str, clause: str | None = None, version: int | None = None, governing_only: bool = False,
) -> dict[str, Any]:
    """Clause text for a contract, each with version, effective date, page, section and a status
    (governing, superseded_by_vN, pending). Filter by clause number ('4.2') or version. By default
    superseded text is included so you can cite both; set governing_only=True for what applies now.
    Use for dispatch dates, penalty rates and caps, and conditions such as force majeure notice."""
    return queries.get_clauses(contract_id, clause, version, governing_only)


_SEARCH_TAIL = (" Use when you don't know which clause covers something (e.g. 'force majeure notice'). Results are "
                "snippets: follow up with get_clauses for full text. Not for numbers you can get from erp_sql.")
_SEARCH_DESCRIPTION = (
    "Search contract clauses by meaning and by exact words together (a clause that says 'penalty' is found by 'late "
    "delivery damages'), across all contracts or one; each row says which of the two found it." + _SEARCH_TAIL
    if queries.search_mode() == "hybrid" else
    "Keyword search over contract clauses, ranked by matching words, across all contracts or one." + _SEARCH_TAIL)


@mcp.tool(description=_SEARCH_DESCRIPTION)
def search_docs(query: str, contract_id: str | None = None) -> dict[str, Any]:
    return queries.search_docs(query, contract_id)


@mcp.tool()
def get_page(contract_id: str, version: int, page: int) -> dict[str, Any]:
    """Raw text of one page of a PDF document (amendments), to check a table or verify a citation.
    DOCX originals have no pages - use get_clauses for those."""
    return queries.get_page(contract_id, version, page)


if __name__ == "__main__":
    mcp.run()
