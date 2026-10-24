"""excel_files MCP server (stdio). Read-only typed tools over the Excel workbooks.

Run:  python -m mrc.mcp_servers.excel_files.server
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.excel_files import queries

mcp = FastMCP("excel_files")


@mcp.tool()
def list_workbooks() -> dict[str, Any]:
    """List the available Excel workbooks with their sheets (and whether each is hidden) and
    file last-modified date. Use first to see which stores have a stock sheet."""
    return queries.list_workbooks()


@mcp.tool()
def get_sheet_metadata(workbook: str) -> dict[str, Any]:
    """Per sheet: visibility, dimensions, merged ranges, hidden columns, last modified. Use to
    judge how stale a workbook is; its date is the file's, not the stock count date."""
    return queries.get_sheet_metadata(workbook)


@mcp.tool()
def profile_sheet(workbook: str, sheet: str | None = None) -> dict[str, Any]:
    """Structure of a sheet BEFORE reading it: which row holds the headers, how headers map to
    fields, whether quantities carry units in the cells, which date formats appear, and which
    formula columns have no cached value. Layouts differ by store - profile when unsure."""
    return queries.profile_sheet(workbook, sheet)


@mcp.tool()
def read_table(
    workbook: str, sheet: str | None = None, material_ids: list[str] | None = None, max_rows: int = 100,
) -> dict[str, Any]:
    """Stock rows from a store workbook, normalised to material_id, material_name, on_hand,
    quality_hold, total_usable, last_counted (ISO) - each quantity with its own *_uom, which is
    None if the sheet states no unit. Pass material_ids to filter. Read the 'warnings' list:
    hidden columns skipped, formulas not evaluated, day-first dates assumed. Does no arithmetic."""
    return queries.read_table(workbook, sheet, material_ids, max_rows)


@mcp.tool()
def search_cells(query: str, workbook: str | None = None) -> dict[str, Any]:
    """Find cells whose text contains the query, across all workbooks or one. Includes hidden
    columns (flagged). Use when you don't know where something is recorded, not for stock
    tables - use read_table for those."""
    return queries.search_cells(query, workbook)


if __name__ == "__main__":
    mcp.run()
