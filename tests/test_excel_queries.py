"""Contract tests for the excel_files query functions against the generated workbooks.

Needs data/excel/*.xlsx (python tasks.py data). Covers the structural parsing challenges
that generate_excel.py plants (CH5) and the two scored defects, EXC-001 (CH2) and EXC-002 (CH3).
"""

from mrc.mcp_servers.excel_files import queries

A, B, C = "stores_stock_STORE-A", "stores_stock_STORE-B", "stores_stock_STORE-C"


def _row(result, material_id):
    return next(r for r in result["rows"] if r["material_id"] == material_id)


def test_list_workbooks_finds_the_three_stores_and_the_two_general_tables():
    res = queries.list_workbooks()
    assert {r["store_id"] for r in res["rows"] if r["store_id"]} == {"STORE-A", "STORE-B", "STORE-C"}
    assert {r["workbook"] for r in res["rows"] if not r["store_id"]} == {"supplier_scorecard", "expedite_log"}
    assert res["source_id"] == "excel_files"


def test_unknown_workbook_is_not_found():
    for fn in (queries.get_sheet_metadata, queries.profile_sheet, queries.read_table):
        assert fn("nope")["error"]["code"] == "not_found"


def test_path_is_not_accepted_as_workbook_name():
    assert queries.read_table("../configs/world")["error"]["code"] == "not_found"


def test_unknown_sheet_is_not_found():
    assert queries.read_table(A, sheet="Nope")["error"]["code"] == "not_found"


def test_metadata_reports_merges_and_hidden_column():
    meta = queries.get_sheet_metadata(A)["rows"][0]
    assert {"A1:B1", "C1:D1", "E1:F1"} <= set(meta["merged_ranges"])
    assert meta["hidden_columns"] == ["F"]


def test_profile_finds_header_below_merged_group_row():
    assert queries.profile_sheet(A)["rows"][0]["header_row"] == 2  # two-row header
    assert queries.profile_sheet(B)["rows"][0]["header_row"] == 1
    assert queries.profile_sheet(C)["rows"][0]["header_row"] == 2  # title row above header


def test_profile_flags_formula_without_cached_value():
    assert queries.profile_sheet(B)["rows"][0]["formula_columns_without_cached_value"] == ["total_usable"]


def test_store_a_parses_embedded_units_and_skips_hidden_column():
    res = queries.read_table(A, material_ids=["MAT-0211"])
    row = _row(res, "MAT-0211")
    assert row["on_hand_uom"] == "kg" and isinstance(row["on_hand"], float)
    assert any("hidden column(s) F" in w for w in res["warnings"])
    assert "Notes" not in row


def test_exc001_value_conflict_is_visible_in_excel_side():
    assert _row(queries.read_table(A, material_ids=["MAT-0211"]), "MAT-0211")["on_hand"] == 310.0


def test_exc002_stale_count_date_surfaces():
    assert _row(queries.read_table(B, material_ids=["MAT-0206"]), "MAT-0206")["last_counted"] == "2026-09-01"


def test_store_b_formula_is_not_evaluated_and_unit_is_missing():
    res = queries.read_table(B, material_ids=["MAT-0206"])
    row = _row(res, "MAT-0206")
    assert row["total_usable"] is None and row["total_usable_formula"].startswith("=")
    assert row["on_hand_uom"] is None
    assert any("no cached value" in w for w in res["warnings"])
    assert any("no unit" in w for w in res["warnings"])


def test_mixed_date_formats_all_normalise_to_iso():
    res = queries.read_table(A)
    assert all(r["last_counted"] and len(r["last_counted"]) == 10 for r in res["rows"])
    assert {r["last_counted_format"] for r in res["rows"]} == {"iso", "dd/mm/yyyy_assumed"}
    assert any("day-first assumed" in w for w in res["warnings"])


def test_store_c_real_dates_need_no_assumption():
    res = queries.read_table(C)
    assert {r["last_counted_format"] for r in res["rows"]} == {"excel_date"}
    assert not any("day-first" in w for w in res["warnings"])


def test_max_rows_truncates():
    res = queries.read_table(A, max_rows=3)
    assert res["count"] == 3 and res["truncated"] is True


def test_search_cells_flags_hidden_columns():
    res = queries.search_cells("MAT-0211")
    assert {r["workbook"] for r in res["rows"]} == {A, B, C}
    assert queries.search_cells("zzz-no-such-text")["error"]["code"] == "empty"
