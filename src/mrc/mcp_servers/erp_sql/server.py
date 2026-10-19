"""erp_sql MCP server (stdio). Read-only typed tools over erp_database.

Run:  python -m mrc.mcp_servers.erp_sql.server
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.erp_sql import queries

mcp = FastMCP("erp_sql")


@mcp.tool()
def list_tables() -> dict[str, Any]:
    """List ERP tables. Use first if unsure what data exists."""
    return queries.list_tables()


@mcp.tool()
def describe_table(table: str) -> dict[str, Any]:
    """Column names and types of one ERP table."""
    return queries.describe_table(table)


@mcp.tool()
def find_project(query: str) -> dict[str, Any]:
    """Find projects by id, name or alias (e.g. 'Alpha'). Returns ALL candidates; if more than one
    matches, ask the user to clarify rather than guessing. Use before get_project/get_bom."""
    return queries.find_project(query)


@mcp.tool()
def find_material(query: str) -> dict[str, Any]:
    """Find materials by id or part of the name (e.g. 'MS Plate'). Use to resolve a material id."""
    return queries.find_material(query)


@mcp.tool()
def find_supplier(query: str) -> dict[str, Any]:
    """Find suppliers by id, name or alias (e.g. 'TATA STEEL')."""
    return queries.find_supplier(query)


@mcp.tool()
def get_project(project_id: str) -> dict[str, Any]:
    """Project header with its milestones and due dates. Needs an exact project_id."""
    return queries.get_project(project_id)


@mcp.tool()
def get_bom(project_id: str) -> dict[str, Any]:
    """BOM lines (material, qty, uom, milestone due date) for a project. 'empty' means no BOM exists."""
    return queries.get_bom(project_id)


@mcp.tool()
def get_stock(material_id: str) -> dict[str, Any]:
    """On-hand and quality-hold quantity per store, with last_updated. Quantities keep their own uom."""
    return queries.get_stock(material_id)


@mcp.tool()
def get_reservations(material_id: str) -> dict[str, Any]:
    """Stock reservations for a material across all projects. Needed to avoid double counting."""
    return queries.get_reservations(material_id)


@mcp.tool()
def get_open_pos(material_id: str) -> dict[str, Any]:
    """Open purchase order lines for a material: qty ordered, qty received so far, promised date.
    Rows are raw ERP; possible duplicate lines are not removed."""
    return queries.get_open_pos(material_id)


@mcp.tool()
def get_po_history(po_line_id: str) -> dict[str, Any]:
    """History of promised-date changes for one PO line (e.g. 'PO-4001-1'). Use to judge reliability."""
    return queries.get_po_history(po_line_id)


if __name__ == "__main__":
    mcp.run()  # stdio transport
