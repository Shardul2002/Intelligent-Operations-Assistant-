"""chat_notes MCP server (stdio). Read-only typed tools over internal chat and meeting minutes.

Run:  python -m mrc.mcp_servers.chat_notes.server
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.chat_notes import queries

mcp = FastMCP("chat_notes")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://chat_notes")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def get_chat_thread(thread_id: str) -> dict[str, Any]:
    """Every message of one internal chat thread in send order: author and role, the text and, found by code, the
    dates written in it (ISO, with the sentence), quantities with the unit exactly as written (not converted),
    vague time phrases and cue words (hedging, correction, condition, hold status). These locate and flag; they do
    not say whether a quantity is a count or a hold, or whether a request was agreed. Read to the end: a thread can
    stop without a decision."""
    return queries.get_chat_thread(thread_id)


@mcp.tool()
def get_meeting_minutes(minutes_id: str | None = None) -> dict[str, Any]:
    """Meeting minutes. With no minutes_id: the list of meetings (id, title, date), newest first. With an id: that
    meeting in full: discussion text, the dates and quantities found in it, and its action items, each flagged
    has_owner true or false (an action with no owner means nobody is recorded as responsible)."""
    return queries.get_meeting_minutes(minutes_id)


@mcp.tool(description=(
    "Search internal chat messages and meeting minutes by meaning and by exact words together, optionally one channel "
    "(like '#planning'); each row says which of the two found it. Snippets only: follow up with get_chat_thread or "
    "get_meeting_minutes." if queries.search_mode() == "hybrid" else
    "Keyword search over internal chat messages and meeting minutes, ranked by matching words, optionally one channel "
    "(like '#planning'). Use when you do not know which thread or meeting covers something (e.g. 'hold', 'reserve', "
    "'expedite'). Snippets only: follow up with get_chat_thread or get_meeting_minutes."))
def search_chat(query: str, channel: str | None = None) -> dict[str, Any]:
    return queries.search_chat(query, channel)


if __name__ == "__main__":
    mcp.run()
