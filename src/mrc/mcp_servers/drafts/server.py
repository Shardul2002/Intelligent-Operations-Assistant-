"""drafts MCP server (stdio). One tool: save a text draft into the sandbox folder. It cannot send anything.

Run:  python -m mrc.mcp_servers.drafts.server
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.drafts import queries

mcp = FastMCP("drafts")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://drafts")
def guide() -> str:
    """What this source does and what it cannot do."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def save_draft(kind: str, to: str, subject: str, body: str) -> dict[str, Any]:
    """Save a text draft for the user to review: kind 'supplier_email' or 'internal_escalation', who it is to (a supplier or a role),
    a subject and the body. Only on the user's request, and only for an action already recommended. Every figure, date and name in the
    draft must come from the results you have been shown; one that does not is refused. The draft is labelled as not sent and nothing
    is ever sent."""
    return queries.save_draft(kind, to, subject, body)


if __name__ == "__main__":
    mcp.run()
