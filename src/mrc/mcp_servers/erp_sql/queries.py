"""Read-only query functions for erp_database (MCP-C2, MCP-C3, MCP-C4).

Plain Python, no MCP dependency, so they can be unit tested directly.
server.py wraps each function as an MCP tool.

Every function returns the same envelope:
    {"source_id", "location", "as_of", "count", "truncated", "rows"}  on success
    {"source_id", "error": {"code", "message"}}                       on failure
Error codes: not_found, empty, truncated, denied (MCP-C4).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
DB_PATH = Path(os.environ.get("MRC_ERP_DB", REPO_ROOT / "data/erp_database.db"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "erp_sql"
MAX_ROWS = 100  # size cap per call (MCP-C3)
MAX_BULK_INPUT = 200  # max material_ids accepted per *_bulk call (~one project's BOM, requirements.md section 3)
MAX_BULK_ROWS = 2000  # higher row cap for *_bulk calls, since the point is covering many materials at once


def _as_of() -> str:
    """World clock from config (DR-G6). Never the real date."""
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _connect() -> sqlite3.Connection:
    # mode=ro enforces read-only at the driver level (GOV-1, NFR-5).
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _run(
    location: str, sql: str, params: tuple = (), *, empty_is_not_found: bool = False, max_rows: int = MAX_ROWS,
) -> dict[str, Any]:
    try:
        with _connect() as conn:
            fetched = conn.execute(sql, params).fetchmany(max_rows + 1)
    except sqlite3.Error as exc:
        return _error("denied", f"database error: {exc}")
    truncated = len(fetched) > max_rows
    rows = [dict(r) for r in fetched[:max_rows]]
    if not rows:
        code = "not_found" if empty_is_not_found else "empty"
        return _error(code, f"no rows for {location}")
    return {
        "source_id": SOURCE_ID,
        "location": location,
        "as_of": _as_of(),
        "count": len(rows),
        "truncated": truncated,
        "rows": rows,
    }


# ---- schema discovery -------------------------------------------------------

def list_tables() -> dict[str, Any]:
    return _run("sqlite_master", "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")


def describe_table(table: str) -> dict[str, Any]:
    # Table name is validated against sqlite_master, never interpolated blindly.
    listing = list_tables()
    if "error" in listing:
        return listing
    if table not in {r["name"] for r in listing["rows"]}:
        return _error("not_found", f"unknown table '{table}'")
    return _run(f"schema:{table}", f"PRAGMA table_info({table})")


# ---- entity lookup (fuzzy, for CH1) -----------------------------------------

def find_material(query: str) -> dict[str, Any]:
    like = f"%{query}%"
    return _run(
        f"materials~'{query}'",
        "SELECT material_id, name, category, uom_default, min_order_qty FROM materials "
        "WHERE material_id LIKE ? OR name LIKE ? OR description LIKE ? ORDER BY material_id",
        (like, like, like),
        empty_is_not_found=True,
    )


def find_supplier(query: str) -> dict[str, Any]:
    like = f"%{query}%"
    return _run(
        f"suppliers~'{query}'",
        "SELECT supplier_id, name, alias_names, default_lead_time_days, is_approved FROM suppliers "
        "WHERE supplier_id LIKE ? OR name LIKE ? OR alias_names LIKE ? ORDER BY supplier_id",
        (like, like, like),
        empty_is_not_found=True,
    )


def find_project(query: str) -> dict[str, Any]:
    """Match by id, name or alias. Returns all candidates so the caller can clarify (CH10)."""
    like = f"%{query}%"
    return _run(
        f"projects~'{query}'",
        "SELECT p.project_id, p.name, p.alias_names, p.project_type, p.customer_name, "
        "COALESCE(m.canonical_value, p.status) AS status, p.last_updated "
        "FROM projects p LEFT JOIN status_map m ON m.code = p.status AND m.domain = 'projects.status' "
        "WHERE p.project_id LIKE ? OR p.name LIKE ? OR p.alias_names LIKE ? ORDER BY p.project_id",
        (like, like, like),
        empty_is_not_found=True,
    )


def find_projects(query: str | None = None, project_type: str | None = None) -> dict[str, Any]:
    """Projects matching a text (id, name or alias) and/or a project type. No filter lists every project. Returns
    all candidates so the caller can see an ambiguity (CH10)."""
    where, params = [], []
    if query:
        where.append("(p.project_id LIKE ? OR p.name LIKE ? OR p.alias_names LIKE ?)")
        params += [f"%{query}%"] * 3
    if project_type:
        where.append("p.project_type = ?")
        params.append(project_type)
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    return _run(
        f"projects~{query or '*'}" + (f",type={project_type}" if project_type else ""),
        "SELECT p.project_id, p.name, p.alias_names, p.project_type, p.customer_name, p.contract_id, "
        "COALESCE(m.canonical_value, p.status) AS status, p.last_updated "
        "FROM projects p LEFT JOIN status_map m ON m.code = p.status AND m.domain = 'projects.status' "
        f"{clause}ORDER BY p.project_id",
        tuple(params),
        empty_is_not_found=True,
    )


def list_projects(project_type: str | None = None) -> dict[str, Any]:
    """All projects, or only those of one project type ('A', 'B' or 'C'). Use for 'Type B projects'
    questions instead of fuzzy-matching a name."""
    where, params = ("WHERE p.project_type = ? ", (project_type,)) if project_type else ("", ())
    return _run(
        f"projects:type={project_type or 'all'}",
        "SELECT p.project_id, p.name, p.alias_names, p.project_type, p.customer_name, p.contract_id, "
        "COALESCE(m.canonical_value, p.status) AS status "
        "FROM projects p LEFT JOIN status_map m ON m.code = p.status AND m.domain = 'projects.status' "
        f"{where}ORDER BY p.project_id",
        params,
        empty_is_not_found=True,
    )


# ---- project data -----------------------------------------------------------

def get_project(project_id: str) -> dict[str, Any]:
    """Project header plus its milestones (one row per milestone)."""
    return _run(
        f"projects:{project_id}",
        "SELECT p.project_id, p.name, p.project_type, p.contract_id, "
        "COALESCE(s.canonical_value, p.status) AS status, "
        "m.milestone_id, m.milestone_name, m.due_date, m.milestone_type "
        "FROM projects p LEFT JOIN project_milestones m ON m.project_id = p.project_id "
        "LEFT JOIN status_map s ON s.code = p.status AND s.domain = 'projects.status' "
        "WHERE p.project_id = ? ORDER BY m.due_date",
        (project_id,),
        empty_is_not_found=True,
    )


def get_bom(project_id: str) -> dict[str, Any]:
    """BOM lines. A project with no BOM returns 'empty' (CH9), not an invented list."""
    exists = _run(f"projects:{project_id}", "SELECT project_id FROM projects WHERE project_id = ?",
                  (project_id,), empty_is_not_found=True)
    if "error" in exists:
        return exists
    return _run(
        f"bom_lines:project={project_id}",
        "SELECT b.bom_line_id, b.material_id, mt.name AS material_name, b.qty_required, b.uom, "
        "b.milestone_id, ms.due_date AS milestone_due "
        "FROM bom_lines b JOIN materials mt ON mt.material_id = b.material_id "
        "LEFT JOIN project_milestones ms ON ms.milestone_id = b.milestone_id "
        "WHERE b.project_id = ? ORDER BY b.bom_line_id",
        (project_id,),
    )


# ---- stock, reservations, purchase orders -----------------------------------

def get_stock(material_id: str) -> dict[str, Any]:
    """Stock per store. Raw quantities with their own uom; no conversion here (FR-C5)."""
    return _run(
        f"stock:material={material_id}",
        "SELECT stock_id, store_id, material_id, qty_on_hand, qty_quality_hold, uom, "
        "last_updated, last_physical_count_date FROM stock WHERE material_id = ? ORDER BY store_id",
        (material_id,),
        empty_is_not_found=True,
    )


def get_reservations(material_id: str) -> dict[str, Any]:
    """Active reservations for a material, across all projects (CH13)."""
    return _run(
        f"reservations:material={material_id}",
        "SELECT r.reservation_id, r.project_id, r.store_id, r.qty_reserved, r.uom, "
        "COALESCE(s.canonical_value, r.status) AS status, r.last_updated "
        "FROM reservations r LEFT JOIN status_map s ON s.code = r.status AND s.domain = 'reservations.status' "
        "WHERE r.material_id = ? ORDER BY r.reservation_id",
        (material_id,),
    )


# ---- bulk variants (NFR-2: a ~100-line BOM must not cost 100+ tool calls) ---

def get_stock_bulk(material_ids: list[str]) -> dict[str, Any]:
    """Stock per store for MULTIPLE materials in one call. Use this instead of N calls
    to get_stock when checking a whole BOM - one call per material does not scale past
    a handful of materials (requirements.md section 3: projects average ~100 BOM lines).
    Accepts up to 200 material_ids; extra ids beyond that are silently dropped - page by
    calling again with the remainder."""
    ids = material_ids[:MAX_BULK_INPUT]
    if not ids:
        return _error("empty", "material_ids must be non-empty")
    placeholders = ",".join("?" for _ in ids)
    return _run(
        f"stock:materials=[{len(ids)} ids]",
        "SELECT stock_id, store_id, material_id, qty_on_hand, qty_quality_hold, uom, "
        f"last_updated, last_physical_count_date FROM stock WHERE material_id IN ({placeholders}) "
        "ORDER BY material_id, store_id",
        tuple(ids),
        empty_is_not_found=True,
        max_rows=MAX_BULK_ROWS,
    )


def get_reservations_bulk(material_ids: list[str]) -> dict[str, Any]:
    """Active reservations for MULTIPLE materials in one call (CH13) - bulk counterpart
    to get_reservations, same 200-material_id input cap as get_stock_bulk."""
    ids = material_ids[:MAX_BULK_INPUT]
    if not ids:
        return _error("empty", "material_ids must be non-empty")
    placeholders = ",".join("?" for _ in ids)
    return _run(
        f"reservations:materials=[{len(ids)} ids]",
        "SELECT r.reservation_id, r.material_id, r.project_id, r.store_id, r.qty_reserved, r.uom, "
        "COALESCE(s.canonical_value, r.status) AS status, r.last_updated "
        "FROM reservations r LEFT JOIN status_map s ON s.code = r.status AND s.domain = 'reservations.status' "
        f"WHERE r.material_id IN ({placeholders}) ORDER BY r.material_id, r.reservation_id",
        tuple(ids),
        max_rows=MAX_BULK_ROWS,
    )


_OPEN_PO_SELECT = (
    "SELECT l.po_line_id, l.po_id, l.material_id, po.supplier_id, l.qty_ordered, l.uom, l.promised_date, "
    "COALESCE(SUM(g.qty_received), 0) AS qty_received, l.last_updated "
    "FROM po_lines l JOIN purchase_orders po ON po.po_id = l.po_id "
    "LEFT JOIN goods_receipts g ON g.po_line_id = l.po_line_id "
    "LEFT JOIN status_map s ON s.code = l.status AND s.domain = 'po_lines.status' "
)


def get_open_pos(material_id: str) -> dict[str, Any]:
    """Open PO lines for a material, with qty already received. Duplicates are NOT removed."""
    return _run(
        f"po_lines:open,material={material_id}",
        _OPEN_PO_SELECT + "WHERE l.material_id = ? AND COALESCE(s.canonical_value, l.status) = 'OPEN' "
        "GROUP BY l.po_line_id ORDER BY l.promised_date",
        (material_id,),
    )


def get_open_pos_bulk(material_ids: list[str]) -> dict[str, Any]:
    """Open PO lines for MULTIPLE materials in one call - bulk counterpart to get_open_pos (same
    200-id cap as the other bulk tools). Duplicates are NOT removed."""
    ids = material_ids[:MAX_BULK_INPUT]
    if not ids:
        return _error("empty", "material_ids must be non-empty")
    placeholders = ",".join("?" for _ in ids)
    return _run(
        f"po_lines:open,materials=[{len(ids)} ids]",
        _OPEN_PO_SELECT + f"WHERE l.material_id IN ({placeholders}) AND COALESCE(s.canonical_value, l.status) = 'OPEN' "
        "GROUP BY l.po_line_id ORDER BY l.material_id, l.promised_date",
        tuple(ids),
        max_rows=MAX_BULK_ROWS,
    )


def get_po_history(po_line_id: str) -> dict[str, Any]:
    """Promised-date revisions for one PO line, oldest first."""
    return _run(
        f"po_line_date_history:{po_line_id}",
        "SELECT history_id, previous_promised_date, new_promised_date, changed_at, reason "
        "FROM po_line_date_history WHERE po_line_id = ? ORDER BY changed_at",
        (po_line_id,),
    )
