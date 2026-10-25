"""erp_sql MCP server (stdio). Read-only typed tools over erp_database.

Run:  python -m mrc.mcp_servers.erp_sql.server

Seven agent-facing tools, all taking lists where that avoids a call per item (project.md D11, D18). Schema browsing,
supplier lookup and PO date history exist as plain functions in queries.py but are not exposed until a scenario needs
them (fewer tools -> better tool choice, smaller prompts).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.erp_sql import queries

mcp = FastMCP("erp_sql")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://erp_sql")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def find_projects(query: str | None = None, project_type: str | None = None) -> dict[str, Any]:
    """Find projects by text (id, name or alias, e.g. 'Alpha') and/or project type ('A', 'B' or 'C'); with no
    arguments, list all. Returns every candidate, with contract id and status. Several matches mean the
    question is ambiguous."""
    return queries.find_projects(query, project_type)


@mcp.tool()
def find_material(query: str) -> dict[str, Any]:
    """Find materials by id or part of the name (e.g. 'MS Plate'). Several materials can share a name; this returns
    every match."""
    return queries.find_material(query)


@mcp.tool()
def get_project(project_id: str) -> dict[str, Any]:
    """Project header (type, contract id, status) with its milestones and due dates. Needs an exact project_id."""
    return queries.get_project(project_id)


@mcp.tool()
def get_bom(project_id: str) -> dict[str, Any]:
    """BOM lines for a project: material, quantity required, unit, milestone due date. 'empty' means no BOM exists."""
    return queries.get_bom(project_id)


@mcp.tool()
def get_stock(material_ids: list[str]) -> dict[str, Any]:
    """On-hand and quality-hold quantity per store, with last_updated, for one or more materials (up to 200 ids in
    one call). Quantities keep their own unit."""
    return queries.get_stock_bulk(material_ids)


@mcp.tool()
def get_reservations(material_ids: list[str]) -> dict[str, Any]:
    """Stock reservations for one or more materials (up to 200 ids), across all projects, with status.
    'empty' means nothing is reserved."""
    return queries.get_reservations_bulk(material_ids)


@mcp.tool()
def get_open_pos(material_ids: list[str]) -> dict[str, Any]:
    """Open purchase-order lines for one or more materials (up to 200 ids): quantity ordered, quantity already
    received, promised date. Rows are raw ERP and possible duplicate lines are not removed."""
    return queries.get_open_pos_bulk(material_ids)


if __name__ == "__main__":
    mcp.run()  # stdio transport
