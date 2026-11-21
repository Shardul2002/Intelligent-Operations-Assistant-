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
    """Versions of a document (original, amendments, releases) with effective dates, which clauses each later
    version supersedes, and whether it is in force or pending. contract_id is the document's id: 'CTR-PRJ-1000'
    (customer contract), 'AGR-SUP-1004' (supplier agreement), 'SPEC-MAT-0204' (material specification), 'SOP-EXP-001',
    'ASL-0001' (approved supplier list), 'QHN-0001' (quality hold notice); a project, supplier or material id ('PRJ-1000',
    'SUP-1004', 'MAT-0204') also works. Look here before relying on a document: the original alone may be out of date."""
    return queries.list_versions(contract_id)


@mcp.tool()
def get_clauses(
    contract_id: str, clause: str | None = None, version: int | None = None, governing_only: bool = False,
) -> dict[str, Any]:
    """Clause text for a document (any id list_versions accepts), each with its type, version, effective date, page,
    section and a status (governing, superseded_by_vN, pending). Filter by clause number ('4.2') or version. By default
    superseded text is included so you can cite both; set governing_only=True for what applies now. Use for dispatch
    dates, penalty rates and caps, supplier minimum order quantities and expedite terms, approved substitutes, who may
    approve an expedite fee, and the current quantity on a quality hold."""
    return queries.get_clauses(contract_id, clause, version, governing_only)


_SEARCH_TAIL = (" Use when you don't know which document or clause covers something (e.g. 'force majeure notice', "
                "'minimum order quantity', 'approved substitute'). Results are "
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
