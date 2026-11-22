"""Read-only query functions for the Excel workbooks (requirements.md section 8.2, MCP-C2..C4).

Plain Python, no MCP dependency, so they can be unit tested directly.
server.py wraps each function as an MCP tool.

Same envelope as erp_sql:
    {"source_id", "location", "as_of", "count", "truncated", "rows"}  on success
    {"source_id", "error": {"code", "message"}}                       on failure
plus a "warnings" list on success: parse issues the caller must not silently ignore
(hidden columns skipped, formulas with no cached value, assumed date formats, units
absent from the sheet). Workbooks are never modified.

Each store keeps its own layout (CH5), so read_table finds the header row itself and
maps headers onto canonical field names; it does NOT compute anything - quantities
are returned as found, with units and parse warnings, for supply_calc to use.

Besides the stock sheets there are two general tables (a supplier scorecard and an expedite log, project.md D37). Their header
row is found as the text-richest row above the first data row (so a title row and merged group labels are skipped) and headers
become snake_case field names; values come back as found, with dates as ISO, "95%" as 95 with unit "%", and "3.2 d" as 3.2 with
unit "d". Anything ambiguous (a column that mixes 0.92 and "95%", DD/MM text dates, hidden columns and sheets) is a warning.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

REPO_ROOT = Path(__file__).resolve().parents[4]
EXCEL_DIR = Path(os.environ.get("MRC_EXCEL_DIR", REPO_ROOT / "data/excel"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "excel_files"
MAX_ROWS = 100
HEADER_SCAN_ROWS = 10  # how far down to look for the header row

# Header text (lower-cased, stripped) -> canonical field name.
FIELD_ALIASES = {
    "material id": "material_id",
    "material name": "material_name",
    "on hand": "on_hand",
    "quality hold": "quality_hold",
    "total usable": "total_usable",
    "last counted": "last_counted",
}
QUANTITY_FIELDS = ("on_hand", "quality_hold", "total_usable")

_QTY_TEXT = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*([A-Za-z]+)\s*$")
_PERCENT = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*%\s*$")
# units a general table may write after a number; anything else ("25k") is left as the text it is
_KNOWN_UNITS = {"d", "days", "day", "kg", "g", "mt", "t", "pcs", "nos", "m", "km", "inr"}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def _as_of() -> str:
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _ok(location: str, rows: list[dict[str, Any]], warnings: list[str], truncated: bool = False) -> dict[str, Any]:
    if not rows:
        return _error("empty", f"no rows for {location}")
    return {
        "source_id": SOURCE_ID,
        "location": location,
        "as_of": _as_of(),
        "count": len(rows),
        "truncated": truncated,
        "rows": rows,
        "warnings": warnings,
    }


def _workbook_path(workbook: str) -> Path | None:
    # Only files that actually sit in EXCEL_DIR; a name is never used as a path.
    for p in EXCEL_DIR.glob("*.xlsx"):
        if workbook in (p.name, p.stem):
            return p
    return None


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()


def _store_id(path: Path) -> str | None:
    m = re.search(r"(STORE-[A-Za-z0-9]+)", path.stem)
    return m.group(1) if m else None


def _hidden_columns(ws) -> list[str]:
    return sorted(
        (letter for letter, dim in ws.column_dimensions.items() if dim.hidden),
        key=lambda c: (len(c), c),
    )


def _detect_header(ws) -> tuple[int, dict[int, str]] | None:
    """First row (within HEADER_SCAN_ROWS) with at least 3 recognised headers.
    Skips title rows and merged group-label rows, which match none or one."""
    for r in range(1, min(ws.max_row, HEADER_SCAN_ROWS) + 1):
        mapping = {}
        for c in range(1, ws.max_column + 1):
            v = ws.cell(row=r, column=c).value
            if isinstance(v, str) and v.strip().lower() in FIELD_ALIASES:
                mapping[c] = FIELD_ALIASES[v.strip().lower()]
        if len(mapping) >= 3:
            return r, mapping
    return None


def _snake(header: str) -> str:
    """'On-time %' -> 'on_time_pct', 'Avg delay (days)' -> 'avg_delay_days', 'PO / line' -> 'po_line'."""
    return re.sub(r"[^a-z0-9]+", "_", header.lower().replace("%", " pct ")).strip("_")


def _detect_generic_header(ws) -> tuple[int, dict[int, str]] | None:
    """Header row of a table that is not a stock sheet: the row with the most text cells (at least 3) above the first data row
    (a row with two or more numbers or dates). A title row has one text cell and merged group labels fewer than the field row."""
    best = None
    for r in range(1, min(ws.max_row, HEADER_SCAN_ROWS) + 1):
        cells = {c: ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)}
        if sum(isinstance(v, (int, float, datetime, date)) and not isinstance(v, bool) for v in cells.values()) >= 2:
            break
        texts = {c: v.strip() for c, v in cells.items() if isinstance(v, str) and v.strip()}
        if len(texts) >= 3 and (best is None or len(texts) > len(best[1])):
            best = (r, texts)
    return (best[0], {c: _snake(t) for c, t in best[1].items()}) if best else None


def _generic_value(raw: Any, field: str, flagged: set[str], sheet: str) -> tuple[Any, dict[str, Any]]:
    """One cell of a general table: (value, extra fields). Dates become ISO, 95% -> 95 with unit '%', '3.2 d' -> 3.2 with unit 'd'."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, {}
    if isinstance(raw, (datetime, date)):
        return (raw.date() if isinstance(raw, datetime) else raw).isoformat(), {f"{field}_format": "excel_date"}
    if not isinstance(raw, str):
        return raw, {}
    s = raw.strip()
    iso, fmt = _parse_date(s)
    if iso is not None:
        if fmt == "dd/mm/yyyy_assumed":
            flagged.add(f"{sheet}: some '{field}' dates are DD/MM/YYYY text, day-first assumed")
        return iso, {f"{field}_format": fmt}
    m = _PERCENT.match(s)
    if m:
        return float(m.group(1)), {f"{field}_unit": "%"}
    m = _QTY_TEXT.match(s)
    if m and m.group(2).lower() in _KNOWN_UNITS:
        return float(m.group(1)), {f"{field}_unit": m.group(2)}
    return s, {}


def _read_generic(ws, ws_v, header_row: int, mapping: dict[int, str], path: Path, name: str, room: int,
                  flagged: set[str]) -> tuple[list[dict[str, Any]], bool]:
    """Rows of a general table below its header, hidden columns left out. Returns (rows, truncated)."""
    hidden = set(_hidden_columns(ws))
    mapping = {c: f for c, f in mapping.items() if get_column_letter(c) not in hidden}
    modified, rows, truncated = _mtime_iso(path), [], False
    for r in range(header_row + 1, ws.max_row + 1):
        rec: dict[str, Any] = {"workbook": path.stem, "sheet": name, "source_row": r, "file_last_modified": modified}
        has_value = False
        for c, field in mapping.items():
            raw, cached = ws.cell(row=r, column=c).value, ws_v.cell(row=r, column=c).value
            if isinstance(raw, str) and raw.startswith("="):
                rec[field], rec[f"{field}_formula"] = None, raw
                if cached is None:
                    flagged.add(f"{name}: '{field}' is a formula with no cached value - not evaluated")
                    continue
                raw = cached
            value, extra = _generic_value(raw, field, flagged, name)
            rec[field] = value
            rec.update(extra)
            has_value = has_value or value is not None
        if not has_value:
            continue  # blank or footer row
        if len(rows) >= room:
            truncated = True
            break
        rows.append(rec)
    for field in set(mapping.values()):  # a column that mixes percent text and bare fractions has no single scale
        values = [x.get(field) for x in rows]
        has_pct = any(x.get(f"{field}_unit") == "%" for x in rows)
        has_fraction = any(isinstance(v, float) and 0 <= v <= 1 and not x.get(f"{field}_unit") for v, x in zip(values, rows))
        if has_pct and has_fraction:
            flagged.add(f"{name}: '{field}' mixes percent values (e.g. 95%) and bare fractions (e.g. 0.92); the scale is not stated")
    return rows, truncated


def _parse_quantity(value: Any) -> tuple[float | None, str | None, str | None]:
    """-> (number, unit, problem). Unit is None when the cell is a bare number."""
    if value is None or value == "":
        return None, None, None
    if isinstance(value, (int, float)):
        return float(value), None, None
    m = _QTY_TEXT.match(str(value))
    if m:
        return float(m.group(1)), m.group(2), None
    return None, None, f"unparseable quantity {value!r}"


def _parse_date(value: Any) -> tuple[str | None, str]:
    """-> (iso date or None, format label)."""
    if isinstance(value, (datetime, date)):
        return (value.date() if isinstance(value, datetime) else value).isoformat(), "excel_date"
    s = str(value).strip() if value is not None else ""
    if _ISO_DATE.match(s):
        return s, "iso"
    m = _DMY_DATE.match(s)
    if m:
        d, mo, y = m.groups()
        return f"{y}-{mo}-{d}", "dd/mm/yyyy_assumed"
    return None, "unrecognised" if s else "blank"


def _sheet_names(path: Path, sheet: str | None, wb) -> list[str] | dict[str, Any]:
    if sheet is None or sheet == "auto":
        visible = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
        return visible or [wb.worksheets[0].title]
    if sheet not in wb.sheetnames:
        return _error("not_found", f"no sheet '{sheet}' in {path.name}; sheets: {wb.sheetnames}")
    return [sheet]


# ---- discovery -------------------------------------------------------------

def list_workbooks() -> dict[str, Any]:
    rows = []
    for p in sorted(EXCEL_DIR.glob("*.xlsx")):
        wb = load_workbook(p, read_only=True)
        rows.append({
            "workbook": p.stem,
            "file": p.name,
            "store_id": _store_id(p),
            "sheets": [{"name": ws.title, "state": ws.sheet_state} for ws in wb.worksheets],
            "last_modified": _mtime_iso(p),
        })
        wb.close()
    return _ok(str(EXCEL_DIR.name), rows, [])


def get_sheet_metadata(workbook: str) -> dict[str, Any]:
    path = _workbook_path(workbook)
    if path is None:
        return _error("not_found", f"unknown workbook '{workbook}'")
    wb = load_workbook(path)
    rows = [{
        "workbook": path.stem,
        "sheet": ws.title,
        "state": ws.sheet_state,
        "dimensions": ws.dimensions,
        "merged_ranges": sorted(str(r) for r in ws.merged_cells.ranges),
        "hidden_columns": _hidden_columns(ws),
        "last_modified": _mtime_iso(path),
    } for ws in wb.worksheets]
    return _ok(f"{path.name}!metadata", rows, [])


def profile_sheet(workbook: str, sheet: str | None = None) -> dict[str, Any]:
    """Structure of a sheet before reading it: header row, column mapping, units, date formats."""
    path = _workbook_path(workbook)
    if path is None:
        return _error("not_found", f"unknown workbook '{workbook}'")
    wb = load_workbook(path)
    wb_vals = load_workbook(path, data_only=True)
    names = _sheet_names(path, sheet, wb)
    if isinstance(names, dict):
        return names

    rows, warnings = [], []
    for name in names:
        ws, ws_v = wb[name], wb_vals[name]
        found = _detect_header(ws)
        if found is None:
            generic = _detect_generic_header(ws)
            if generic is None:
                warnings.append(f"{name}: no header row recognised in first {HEADER_SCAN_ROWS} rows")
                continue
            header_row, mapping = generic
            hidden = set(_hidden_columns(ws))
            formats = set()
            for r in range(header_row + 1, ws.max_row + 1):
                for c in mapping:
                    v = ws.cell(row=r, column=c).value
                    if isinstance(v, (datetime, date)) or (isinstance(v, str) and _parse_date(v)[0] is not None):
                        formats.add(_parse_date(v)[1])
            rows.append({
                "workbook": path.stem, "sheet": name, "layout": "general table", "header_row": header_row, "data_start_row": header_row + 1,
                "columns": [{"column": get_column_letter(c), "header": ws.cell(row=header_row, column=c).value, "canonical": f,
                             "hidden": get_column_letter(c) in hidden} for c, f in mapping.items()],
                "merged_ranges": sorted(str(r) for r in ws.merged_cells.ranges), "date_formats": sorted(formats),
            })
            continue
        header_row, mapping = found
        hidden = set(_hidden_columns(ws))
        columns, units, date_formats, formula_no_cache = [], set(), set(), []
        for c in range(1, ws.max_column + 1):
            letter = get_column_letter(c)
            header = ws.cell(row=header_row, column=c).value
            columns.append({
                "column": letter, "header": header,
                "canonical": mapping.get(c), "hidden": letter in hidden,
            })
            canonical = mapping.get(c)
            for r in range(header_row + 1, ws.max_row + 1):
                raw, cached = ws.cell(row=r, column=c).value, ws_v.cell(row=r, column=c).value
                if canonical in QUANTITY_FIELDS:
                    if isinstance(raw, str) and raw.startswith("="):
                        if cached is None and canonical not in formula_no_cache:
                            formula_no_cache.append(canonical)
                    else:
                        units.add(_parse_quantity(raw)[1])
                elif canonical == "last_counted":
                    date_formats.add(_parse_date(raw)[1])
        rows.append({
            "workbook": path.stem, "sheet": name, "store_id": _store_id(path),
            "header_row": header_row, "data_start_row": header_row + 1,
            "columns": columns,
            "merged_ranges": sorted(str(r) for r in ws.merged_cells.ranges),
            "quantity_units": sorted(u for u in units if u) or None,
            "quantity_unit_in_cells": any(units - {None}),
            "date_formats": sorted(date_formats),
            "formula_columns_without_cached_value": formula_no_cache,
        })
    return _ok(f"{path.name}!profile", rows, warnings)


# ---- data ------------------------------------------------------------------

def read_table(
    workbook: str, sheet: str | None = None, material_ids: list[str] | None = None, max_rows: int = MAX_ROWS,
) -> dict[str, Any]:
    """Stock rows normalised to canonical fields, one dict per material row.

    Quantities: {"on_hand": 358.9, "on_hand_uom": "kg"}; uom is None when the sheet
    states no unit (a warning says so - do not assume it matches the ERP's). Formula
    cells with no cached value come back as None with the formula text under
    "<field>_formula"; this server never evaluates them.
    """
    path = _workbook_path(workbook)
    if path is None:
        return _error("not_found", f"unknown workbook '{workbook}'")
    wb = load_workbook(path)
    wb_vals = load_workbook(path, data_only=True)
    names = _sheet_names(path, sheet, wb)
    if isinstance(names, dict):
        return names

    wanted = set(material_ids) if material_ids else None
    cap = min(max_rows, MAX_ROWS)
    rows, warnings, truncated = [], [], False
    if sheet in (None, "auto"):
        hidden_sheets = [ws.title for ws in wb.worksheets if ws.sheet_state != "visible"]
        if hidden_sheets:
            warnings.append(f"hidden sheet(s) not read: {', '.join(hidden_sheets)} (read one by name with sheet=...)")
    store_id, modified = _store_id(path), _mtime_iso(path)

    for name in names:
        ws, ws_v = wb[name], wb_vals[name]
        found = _detect_header(ws)
        if found is None:
            generic = _detect_generic_header(ws)
            if generic is None:
                warnings.append(f"{name}: no header row recognised in first {HEADER_SCAN_ROWS} rows")
                continue
            hidden_cols = _hidden_columns(ws)
            if hidden_cols:
                warnings.append(f"{name}: hidden column(s) {', '.join(hidden_cols)} not read")
            if wanted is not None:
                warnings.append(f"{name}: material_ids ignored, this sheet is a general table with no material column")
            flagged_g: set[str] = set()
            got, cut = _read_generic(ws, ws_v, generic[0], generic[1], path, name, cap - len(rows), flagged_g)
            rows += got
            truncated = truncated or cut
            warnings.extend(sorted(flagged_g))
            continue
        header_row, mapping = found
        hidden = set(_hidden_columns(ws))
        if hidden:
            warnings.append(f"{name}: hidden column(s) {', '.join(sorted(hidden))} not read")
        mapping = {c: f for c, f in mapping.items() if get_column_letter(c) not in hidden}
        flagged: set[str] = set()

        for r in range(header_row + 1, ws.max_row + 1):
            rec: dict[str, Any] = {
                "workbook": path.stem, "sheet": name, "store_id": store_id,
                "source_row": r, "file_last_modified": modified,
            }
            for c, field in mapping.items():
                raw, cached = ws.cell(row=r, column=c).value, ws_v.cell(row=r, column=c).value
                if field in QUANTITY_FIELDS:
                    if isinstance(raw, str) and raw.startswith("="):
                        rec[field], rec[f"{field}_uom"], rec[f"{field}_formula"] = None, None, raw
                        if cached is None:
                            flagged.add(f"{name}: '{field}' is a formula with no cached value - not evaluated")
                            continue
                        raw = cached
                    qty, uom, problem = _parse_quantity(raw)
                    rec[field], rec[f"{field}_uom"] = qty, uom
                    if problem:
                        flagged.add(f"{name}: {problem}")
                    elif qty is not None and uom is None:
                        flagged.add(f"{name}: '{field}' has no unit in the sheet")
                elif field == "last_counted":
                    iso, fmt = _parse_date(raw)
                    rec[field], rec["last_counted_format"] = iso, fmt
                    if fmt == "dd/mm/yyyy_assumed":
                        flagged.add(f"{name}: some 'last_counted' dates are DD/MM/YYYY text, day-first assumed")
                    elif fmt == "unrecognised":
                        flagged.add(f"{name}: unrecognised date {raw!r}")
                else:
                    rec[field] = raw
            if not rec.get("material_id"):
                continue  # blank or footer row
            if wanted is not None and rec["material_id"] not in wanted:
                continue
            if len(rows) >= cap:
                truncated = True
                break
            rows.append(rec)
        warnings.extend(sorted(flagged))

    return _ok(f"{path.name}!{','.join(names)}", rows, warnings, truncated)


def search_cells(query: str, workbook: str | None = None) -> dict[str, Any]:
    """Case-insensitive substring search over cell text and values, hidden columns included
    (flagged), for when you don't know which workbook or column holds something."""
    paths = [_workbook_path(workbook)] if workbook else sorted(EXCEL_DIR.glob("*.xlsx"))
    if workbook and paths[0] is None:
        return _error("not_found", f"unknown workbook '{workbook}'")
    needle = query.lower()
    rows, truncated = [], False
    for path in paths:
        wb = load_workbook(path, data_only=True)
        for ws in wb.worksheets:
            hidden = set(_hidden_columns(ws))
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None and needle in str(cell.value).lower():
                        if len(rows) >= MAX_ROWS:
                            truncated = True
                            break
                        rows.append({
                            "workbook": path.stem, "sheet": ws.title, "cell": cell.coordinate,
                            "value": str(cell.value), "hidden_column": cell.column_letter in hidden,
                            "hidden_sheet": ws.sheet_state != "visible",
                        })
    return _ok(f"cells~'{query}'", rows, [], truncated)
