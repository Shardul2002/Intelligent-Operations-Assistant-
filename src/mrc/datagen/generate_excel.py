"""Seeded generator for the Excel workbooks (DR-G1, DR-G2, DR-G7): the three stores' stock sheets, a supplier scorecard and an
expedite log. The planner tracker and the project schedule of requirements.md section 7.1 are not built (project.md D37).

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
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook
from openpyxl.styles import Font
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


# ---- supplier scorecard and expedite log (project.md D37) ---------------------------------------------------------

OPS_BAND_FEE = 12_500        # INR: above the Planning Manager's band (INR 10,000) in the expedite procedure
CURRENT_EXPEDITE_PO = "PO4005-1"
CURRENT_EXPEDITE_FEE = "INR 12,000"
CURRENT_EXPEDITE_DEADLINE = "22 Oct"
# supplier id -> (POs delivered, on-time share, average delay in days, rating, comment, last reviewed, how the name is written)
SCORECARD = {
    "SUP-1000": (12, 0.92, 1.5, "A", "", "2026-10-05", "Tata Steel"),
    "SUP-1001": (9, 0.95, 1.0, "A", "reliable", "2026-06-30", "L&T Elec"),
    "SUP-1002": (7, 0.71, 4.8, "C", "slips on balance shipments", "2026-10-05", "Siddharth Fasteners"),
    "SUP-1003": (10, 0.80, 3.2, "B", "", "2026-10-05", "Apex Cables"),
    "SUP-1004": (8, 0.88, 2.0, "B", "", "05/10/2026", "Bharat Alloys"),
    "SUP-1005": (11, 0.90, 1.8, "A", "", "2026-10-05", "Precision Comp"),
    "SUP-1006": (6, 0.83, 2.5, "B", "", "2026-10-05", "Global Gasket"),
    "SUP-1007": (None, None, None, "", "new vendor - no history", "", "KAV8"),
}


def _write_scorecard(path: Path) -> None:
    """Merged title, a two-row header (group labels over field names), mixed percent/date writing, a hidden column and a
    supplier with no history."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Scorecard"
    ws.cell(row=1, column=1, value="Supplier scorecard - H1 2026").font = Font(bold=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    for col, text in ((1, "Supplier"), (3, "Delivery performance, last 6 months"), (6, "Review")):
        ws.cell(row=2, column=col, value=text)
    ws.merge_cells("A2:B2")
    ws.merge_cells("C2:E2")
    ws.merge_cells("F2:H2")
    headers = ["Supplier", "Supplier ID", "POs delivered", "On-time %", "Avg delay (days)", "Rating", "Comment", "Last reviewed", "Internal score"]
    for col, text in enumerate(headers, start=1):
        ws.cell(row=3, column=col, value=text)
    for i, (sid, (pos, ontime, delay, rating, comment, reviewed, written)) in enumerate(SCORECARD.items()):
        r = 4 + i
        ws.cell(row=r, column=1, value=written)
        ws.cell(row=r, column=2, value=sid if i % 3 != 2 else None)  # some rows carry no ID: match by name
        ws.cell(row=r, column=3, value=pos)
        ws.cell(row=r, column=4, value=(f"{round(ontime * 100)}%" if i % 2 else ontime) if ontime is not None else None)
        ws.cell(row=r, column=5, value=(f"{delay} d" if i == 3 else delay) if delay is not None else None)
        ws.cell(row=r, column=6, value=rating or None)
        ws.cell(row=r, column=7, value=comment or None)
        ws.cell(row=r, column=8, value=reviewed or None)
        ws.cell(row=r, column=9, value=round((ontime or 0) * 10 - (delay or 0) * 0.3, 1))
    ws.column_dimensions["I"].hidden = True
    wb.save(path)


def _write_expedite_log(path: Path) -> None:
    """One visible sheet in mixed writing (real dates and DD/MM text, fees as numbers, 'INR 12,500', '25k') and a hidden archive."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Log"
    headers = ["Date requested", "PO / line", "Supplier", "Fee (INR)", "Requested by", "Approver", "Approved on", "Status", "Notes", "Finance code"]
    for col, text in enumerate(headers, start=1):
        ws.cell(row=1, column=col, value=text)
    rows = [
        (date(2026, 8, 12), "PO 3987", "Tata Steel", 8000, "Priya", "Planning Manager", date(2026, 8, 12), "Approved", "2 days early", "FC-118"),
        ("14/09/2026", "PO3991-1", "L&T Elec", f"INR {OPS_BAND_FEE:,}", "Priya", "Planning Manager", "14/09/2026", "Approved", "urgent for a customer build", "FC-121"),
        (date(2026, 9, 28), "PO 3994", "Apex Cables", "25k", "Vikram", "Operations Head", date(2026, 9, 29), "Approved", None, "FC-124"),
        (date(2026, 10, 2), "PO 3998", "Global Gasket", 6000, "Meera", None, None, "Rejected", "price validity expired", "FC-127"),
        (date(2026, 10, 15), CURRENT_EXPEDITE_PO, "Precision Comp", CURRENT_EXPEDITE_FEE, "Priya", None, None, "Pending",
         f"supplier deadline {CURRENT_EXPEDITE_DEADLINE}; offer to pull in to 2 Nov", "FC-131"),
    ]
    for r, row in enumerate(rows, start=2):
        for c, value in enumerate(row, start=1):
            ws.cell(row=r, column=c, value=value)
    ws.column_dimensions["J"].hidden = True
    archive = wb.create_sheet("Archive 2025")
    archive.sheet_state = "hidden"
    for col, text in enumerate(headers[:8], start=1):
        archive.cell(row=1, column=col, value=text)
    for r, row in enumerate([(date(2025, 11, 3), "PO 3412", "Bharat Alloys", 7000, "Priya", "Planning Manager", date(2025, 11, 3), "Approved"),
                             (date(2025, 12, 9), "PO 3470", "Tata Steel", 15000, "Vikram", "Operations Head", date(2025, 12, 10), "Approved")], start=2):
        for c, value in enumerate(row, start=1):
            archive.cell(row=r, column=c, value=value)
    wb.save(path)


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
    _write_scorecard(out_dir / "supplier_scorecard.xlsx")
    _write_expedite_log(out_dir / "expedite_log.xlsx")

    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({
        "note": "Planted defects for the Excel workbooks (stores stock sheets, supplier scorecard, expedite log) (DR-G7). "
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
            {
                "id": "EXC-003", "type": "stale_optimistic_record", "ch_tag": "CH3", "location": "supplier_scorecard.xlsx!Scorecard (SUP-1001)",
                "description": "Larsen Electricals is scored 95% on time, average delay 1 day, last reviewed 2026-06-30; the ERP's date history for "
                               "PO-4001-1 and the supplier's own mail show repeated slips (31 Oct, 10 Nov, 24 Nov).",
            },
            {
                "id": "EXC-004", "type": "no_history", "ch_tag": "CH9", "location": "supplier_scorecard.xlsx!Scorecard (SUP-1007, written 'KAV8')",
                "description": "Kestrel Approved Vendor 8 has no delivery history: every figure is blank and the comment says new vendor.",
            },
            {
                "id": "EXC-005", "type": "approval_above_authority", "ch_tag": "CH8", "location": "expedite_log.xlsx!Log (PO3991-1)",
                "description": f"An expedite fee of INR {OPS_BAND_FEE:,} is recorded as approved by the Planning Manager; the expedite procedure "
                               "(SOP-EXP-001) gives the Planning Manager authority only up to INR 10,000.",
            },
            {
                "id": "EXC-006", "type": "pending_expedite", "ch_tag": "CH7", "location": f"expedite_log.xlsx!Log ({CURRENT_EXPEDITE_PO})",
                "description": f"The INR 12,000 expedite on PO-4005-1 is Pending with no approver; the supplier's deadline is {CURRENT_EXPEDITE_DEADLINE}. "
                               "The chat and the mail agree: nobody approved it.",
            },
            {
                "id": "EXC-007", "type": "supplier_name_variants", "ch_tag": "CH1", "location": "supplier_scorecard.xlsx, expedite_log.xlsx",
                "description": "Suppliers are written as 'L&T Elec', 'Precision Comp', 'KAV8', 'Apex Cables'; some scorecard rows carry no supplier ID.",
            },
        ],
    }, indent=2))

    print(f"Wrote 5 workbooks to {out_dir}")
    print(f"Wrote {truth_path} (7 planted defects logged)")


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
