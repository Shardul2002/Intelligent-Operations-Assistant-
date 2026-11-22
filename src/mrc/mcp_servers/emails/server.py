"""emails MCP server (stdio). Read-only typed tools over the supplier correspondence.

Run:  python -m mrc.mcp_servers.emails.server
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.emails import queries

mcp = FastMCP("emails")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://emails")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def list_threads_for_po(po_id: str) -> dict[str, Any]:
    """The email threads about one purchase order, newest first: subject, number of messages, first and last
    send time and who wrote last. po_id may be written 'PO-4001', 'PO4001', 'P.O. 4001', 'PO-4001-1' or '4001'.
    Use to find what suppliers have said about an order; then read the threads with get_thread."""
    return queries.list_threads_for_po(po_id)


@mcp.tool()
def get_thread(thread_id: str) -> dict[str, Any]:
    """Every message of one thread in send order, with the full text, sender, direction (inbound from the
    supplier or outbound from us) and, found by code, the dates written in each message (normalised to ISO,
    with the sentence, whether they sit in quoted earlier mail, and what was assumed to read them), vague time
    phrases that are not dates, and hedging / correction / condition cue words. These locate and flag; they do
    not say whether a date is a promise. Read the whole thread: a later message can correct an earlier one."""
    return queries.get_thread(thread_id)


@mcp.tool(description=(
    "Search message text and subjects by meaning and by exact words together, optionally for one purchase order; "
    "each row says which of the two found it. Snippets only, each with its place in its thread: follow up with get_thread."
    if queries.search_mode() == "hybrid" else
    "Keyword search over email messages, ranked by matching words, optionally for one purchase order. Use when you "
    "do not know which order or thread covers something (e.g. 'quality hold', 'expedite fee', 'MOQ'). Snippets "
    "only, each with its place in its thread: a later message can change it, so follow up with get_thread."))
def search_emails(query: str, po_id: str | None = None) -> dict[str, Any]:
    return queries.search_emails(query, po_id)


if __name__ == "__main__":
    mcp.run()
