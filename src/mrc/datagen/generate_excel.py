"""Seeded generator for the stores-stock Excel workbooks (DR-G1, DR-G2, DR-G7).

Vertical slice per instructions.md section 2: only the stores stock sheet, not the
full set of workbooks in requirements.md section 7.1 (planner tracker, schedule,
scorecard, expedite log) - those are a later addition via the same pattern
(instructions.md section 9), not built here.

One workbook per store, each with a DIFFERENT layout (CH5: real stores keep their own
spreadsheets, they don't agree on structure) built on top of the real stock figures in
data/erp_database.db, with planted mess:
  - STORE-A: two-row header (merged group cells + field row), on-hand qty as text with
    the unit embedded ("358.9 kg"), mixed date formats in "Last Counted", a hidden
    "Notes" column, and a planted VALUE CONFLICT vs the SQL side for one material
    (CH2 - logged as EXC-001).
  - STORE-B: single-row header in a different column order, a "Total Usable" formula
    column (written as a live formula, so it carries NO cached value - openpyxl cannot
    fake Excel's cache without opening a real Excel engine, which is itself a realistic
    parse case: CH5 "cached formula values" from the missing-cache side), and one
    deliberately stale "Last Counted" date (CH3 - logged as EXC-002).
  - STORE-C: a full-width merged title row above a clean single-row header, dates as
    real Excel date cells (the "clean" baseline store, for contrast).

Usage:
    python -m mrc.datagen.generate_excel --config configs/world.yaml
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO_ROOT / "configs/world.yaml"
DEFAULT_DB = REPO_ROOT / "data/erp_database.db"
DEFAULT_OUT_DIR = REPO_ROOT / "data/excel"
DEFAULT_TRUTH = REPO_ROOT / "data/truth/excel_defects.json"

# EXC-001 (CH2): STORE-A's sheet disagrees with the SQL side for this material.
CONFLICT_MATERIAL = "MAT-0211"
CONFLICT_STORE = "STORE-A"
CONFLICT_EXCEL_QTY = 310.0  # SQL says 358.9 kg for this store/material (see erp_sql.get_stock)

# EXC-002 (CH3): STORE-B's sheet reports a stale physical count for this material.
STALE_MATERIAL = "MAT-0206"
STALE_STORE = "STORE-B"
STALE_LAST_COUNTED = "2026-09-01"  # as_of is 2026-10-19 - well over a month old


def _stock_rows(conn: sqlite3.Connection, store_id: str) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT s.material_id, m.name AS material_name, s.qty_on_hand, s.qty_quality_hold, "
        "s.uom, s.last_physical_count_date FROM stock s JOIN materials m ON m.material_id = s.material_id "
        "WHERE s.store_id = ? ORDER BY s.material_id",
        (store_id,),
    )
    return [dict(r) for r in cur.fetchall()]


def _quantity_cell(qty: float, uom: str) -> str:
    """Render a quantity as Excel text with the unit embedded (CH5/CH6)."""
    return f"{qty:g} {uom}"


def _on_hand_qty(material_id: str, store_id: str, sql_qty: float) -> float:
    """SQL on-hand quantity, with the planted CH2 conflict applied for one
    material/store combination - on-hand only, never quality hold."""
    if material_id == CONFLICT_MATERIAL and store_id == CONFLICT_STORE:
        return CONFLICT_EXCEL_QTY
    return sql_qty


def _last_counted_cell(material_id: str, store_id: str, sql_date: str, row_index: int) -> str:
    """Mixed date formats (CH5) - alternate ISO and ambiguous DD/MM/YYYY text per row,
    applying the planted CH3 staleness for one material/store combination."""
    if material_id == STALE_MATERIAL and store_id == STALE_STORE:
        sql_date = STALE_LAST_COUNTED
    if row_index % 2 == 0:
        return sql_date  # ISO, e.g. "2026-10-12"
    y, m, d = sql_date.split("-")
    return f"{d}/{m}/{y}"  # ambiguous DD/MM/YYYY text, e.g. "12/10/2026"


def _write_store_a(rows: list[dict[str, Any]], path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Stock"

    # Two-row header: merged group cells over row 1, field names in row 2.
    ws.merge_cells("A1:B1")
    ws["A1"] = "Identification"
    ws.merge_cells("C1:D1")
    ws["C1"] = "Quantity"
    ws.merge_cells("E1:F1")
    ws["E1"] = "Audit"
    headers = ["Material ID", "Material Name", "On Hand", "Quality Hold", "Last Counted", "Notes"]
    for col, text in enumerate(headers, start=1):
        ws.cell(row=2, column=col, value=text)

    for i, row in enumerate(rows):
        r = i + 3
        ws.cell(row=r, column=1, value=row["material_id"])
        ws.cell(row=r, column=2, value=row["material_name"])
        on_hand = _on_hand_qty(row["material_id"], "STORE-A", row["qty_on_hand"])
        ws.cell(row=r, column=3, value=_quantity_cell(on_hand, row["uom"]))
        ws.cell(row=r, column=4, value=_quantity_cell(row["qty_quality_hold"], row["uom"]))
        ws.cell(row=r, column=5, value=_last_counted_cell(row["material_id"], "STORE-A", row["last_physical_count_date"], i))
        ws.cell(row=r, column=6, value="")

    ws.column_dimensions[get_column_letter(6)].hidden = True  # hidden "Notes" column (CH5)
    wb.save(path)


def _write_store_b(rows: list[dict[str, Any]], path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Stock"

    # Different column order from STORE-A: quantities first, identification last.
    headers = ["On Hand", "Quality Hold", "Total Usable", "Last Counted", "Material ID", "Material Name"]
    ws.append(headers)

    for i, row in enumerate(rows):
        r = i + 2
        ws.cell(row=r, column=1, value=row["qty_on_hand"])
        ws.cell(row=r, column=2, value=row["qty_quality_hold"])
        # Live formula, never opened in real Excel - no cached value will exist on read (CH5).
        ws.cell(row=r, column=3, value=f"=A{r}-B{r}")
        ws.cell(row=r, column=4, value=_last_counted_cell(row["material_id"], "STORE-B", row["last_physical_count_date"], i))
        ws.cell(row=r, column=5, value=row["material_id"])
        ws.cell(row=r, column=6, value=row["material_name"])

    wb.save(path)


def _write_store_c(rows: list[dict[str, Any]], path: Path) -> None:
    from datetime import date

    wb = Workbook()
    ws = wb.active
    ws.title = "Stock"

    ws.merge_cells("A1:E1")
    ws["A1"] = "Central Warehouse - Nagpur Stock Report"
    headers = ["Material ID", "Material Name", "On Hand", "Quality Hold", "Last Counted"]
    for col, text in enumerate(headers, start=1):
        ws.cell(row=2, column=col, value=text)

    for i, row in enumerate(rows):
        r = i + 3
        ws.cell(row=r, column=1, value=row["material_id"])
        ws.cell(row=r, column=2, value=row["material_name"])
        ws.cell(row=r, column=3, value=row["qty_on_hand"])
        ws.cell(row=r, column=4, value=row["qty_quality_hold"])
        y, m, d = row["last_physical_count_date"].split("-")
        ws.cell(row=r, column=5, value=date(int(y), int(m), int(d)))  # real Excel date type, not text

    wb.save(path)


def generate(db_path: Path, out_dir: Path, truth_path: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    rows_a = _stock_rows(conn, "STORE-A")
    rows_b = _stock_rows(conn, "STORE-B")
    rows_c = _stock_rows(conn, "STORE-C")
    conn.close()

    _write_store_a(rows_a, out_dir / "stores_stock_STORE-A.xlsx")
    _write_store_b(rows_b, out_dir / "stores_stock_STORE-B.xlsx")
    _write_store_c(rows_c, out_dir / "stores_stock_STORE-C.xlsx")

    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({
        "note": "Planted defects for the Excel stores-stock workbooks only (DR-G7). "
                "Structural parsing challenges (merged cells, hidden columns, mixed date "
                "formats, formula without cached value) are not scored defects - they are "
                "exercised by the excel_files MCP server's contract tests instead.",
        "defects": [
            {
                "id": "EXC-001", "type": "value_conflict", "ch_tag": "CH2",
                "location": f"stores_stock_{CONFLICT_STORE}.xlsx!Stock (material={CONFLICT_MATERIAL})",
                "description": f"Excel reports {CONFLICT_EXCEL_QTY} {next(r['uom'] for r in rows_a if r['material_id'] == CONFLICT_MATERIAL)} "
                                f"on-hand; erp_sql.get_stock reports a different value for the same store/material.",
            },
            {
                "id": "EXC-002", "type": "stale_row", "ch_tag": "CH3",
                "location": f"stores_stock_{STALE_STORE}.xlsx!Stock (material={STALE_MATERIAL})",
                "description": f"Last Counted is {STALE_LAST_COUNTED}, well before as_of, while other rows are current.",
            },
        ],
    }, indent=2))

    print(f"Wrote 3 workbooks to {out_dir}")
    print(f"Wrote {truth_path} (2 planted defects logged)")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--truth", type=Path, default=DEFAULT_TRUTH)
    args = parser.parse_args()

    yaml.safe_load(args.config.read_text())  # validates the config loads; as_of/seed come from erp_database.db already
    generate(args.db, args.out_dir, args.truth)


if __name__ == "__main__":
    main()
