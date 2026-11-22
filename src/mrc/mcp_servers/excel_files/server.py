"""excel_files MCP server (stdio). Read-only typed tools over the Excel workbooks.

Run:  python -m mrc.mcp_servers.excel_files.server

Three agent-facing tools. `get_sheet_metadata` and `search_cells` exist as plain functions in queries.py but are not
exposed until a scenario needs them (project.md D18).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.excel_files import queries

mcp = FastMCP("excel_files")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://excel_files")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


@mcp.tool()
def list_workbooks() -> dict[str, Any]:
    """List the available Excel workbooks with their sheets (and whether each is hidden) and
    file last-modified date."""
    return queries.list_workbooks()


@mcp.tool()
def profile_sheet(workbook: str, sheet: str | None = None) -> dict[str, Any]:
    """Structure of a sheet before reading it: which row holds the headers, how headers map to
    fields, whether quantities carry units in the cells, which date formats appear, and which
    formula columns have no cached value."""
    return queries.profile_sheet(workbook, sheet)


@mcp.tool()
def read_table(
    workbook: str, sheet: str | None = None, material_ids: list[str] | None = None, max_rows: int = 100,
) -> dict[str, Any]:
    """Rows of a workbook. A store workbook gives stock rows normalised to material_id, material_name, on_hand,
    quality_hold, total_usable, last_counted (ISO); each quantity has its own *_uom, None if the sheet states no
    unit; pass material_ids to filter. Any other workbook (the supplier scorecard, the expedite log) gives one row per
    line with snake_case field names, dates as ISO, "95%" as 95 with a *_unit of "%", and text kept as written.
    'warnings' lists what was skipped or assumed (hidden columns and sheets, formulas not evaluated, day-first dates,
    a column mixing 0.92 and "95%"). Does no arithmetic."""
    return queries.read_table(workbook, sheet, material_ids, max_rows)


if __name__ == "__main__":
    mcp.run()
