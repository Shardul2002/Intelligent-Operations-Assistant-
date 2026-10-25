"""Tool contract tests for erp_sql queries against the generated ERP db (seed 42)."""

import pytest

from mrc.mcp_servers.erp_sql import queries


def test_envelope_has_provenance():
    r = queries.get_stock("MAT-0201")
    assert r["source_id"] == "erp_sql" and r["as_of"] == "2026-10-19" and r["rows"]


def test_find_project_alias():
    r = queries.find_project("Alpha Phase 2")
    assert r["rows"][0]["project_id"] == "PRJ-1000"


def test_unknown_project_is_not_found():
    assert queries.get_bom("PRJ-9999")["error"]["code"] == "not_found"


def test_missing_bom_is_empty_not_invented():  # CH9, DEF-001
    assert queries.get_bom("PRJ-1003")["error"]["code"] == "empty"


def test_bom_present():
    assert queries.get_bom("PRJ-1000")["count"] >= 6


def test_duplicate_po_line_visible():  # DEF-003: not silently removed
    mid = queries.get_open_pos  # noqa: F841
    from mrc.mcp_servers.erp_sql.queries import _run
    mat = _run("x", "SELECT material_id FROM po_lines WHERE po_line_id='PO-4000-1'")["rows"][0]["material_id"]
    ids = [r["po_line_id"] for r in queries.get_open_pos(mat)["rows"]]
    assert "PO-4000-1" in ids and "PO-4000-1-DUP" in ids


def test_po_history():  # DEF-004
    assert queries.get_po_history("PO-4001-1")["count"] == 1


def test_describe_rejects_unknown_table():
    assert queries.describe_table("x; DROP TABLE stock")["error"]["code"] == "not_found"


def test_db_is_read_only():
    with queries._connect() as conn, pytest.raises(Exception):
        conn.execute("DELETE FROM stock")


def test_stock_bulk_covers_all_requested_materials_in_one_call():
    r = queries.get_stock_bulk(["MAT-0200", "MAT-0202", "MAT-0207"])
    assert {row["material_id"] for row in r["rows"]} == {"MAT-0200", "MAT-0202", "MAT-0207"}


def test_stock_bulk_matches_single_material_calls():
    bulk = queries.get_stock_bulk(["MAT-0200"])["rows"]
    single = queries.get_stock("MAT-0200")["rows"]
    assert bulk == single


def test_reservations_bulk_surfaces_other_project_contention():  # CH13
    r = queries.get_reservations_bulk(["MAT-0200", "MAT-0202"])
    by_material = {row["material_id"]: row["project_id"] for row in r["rows"]}
    assert by_material == {"MAT-0200": "PRJ-1000", "MAT-0202": "PRJ-1002"}


def test_bulk_empty_input_is_an_error_not_a_silent_empty_result():
    assert queries.get_stock_bulk([])["error"]["code"] == "empty"


def test_list_projects_by_type_and_all():
    assert [r["project_id"] for r in queries.list_projects("B")["rows"]] == ["PRJ-1001"]
    assert queries.list_projects()["count"] == 4
    assert queries.list_projects("Z")["error"]["code"] == "not_found"
    row = queries.list_projects("A")["rows"][0]
    assert row["contract_id"].startswith("CTR-") and row["status"] == "ACTIVE"


def test_open_pos_bulk_matches_single_calls_and_carries_material_id():
    ids = ["MAT-0200", "MAT-0202"]
    bulk = queries.get_open_pos_bulk(ids)["rows"]
    single = [r for m in ids for r in queries.get_open_pos(m)["rows"]]
    assert sorted(r["po_line_id"] for r in bulk) == sorted(r["po_line_id"] for r in single)
    assert {r["material_id"] for r in bulk} == set(ids)
    assert queries.get_open_pos_bulk([])["error"]["code"] == "empty"


def test_find_projects_combines_text_and_type_filters():
    assert [r["project_id"] for r in queries.find_projects("Alpha")["rows"]] == ["PRJ-1000"]
    assert [r["project_id"] for r in queries.find_projects(None, "B")["rows"]] == ["PRJ-1001"]
    assert queries.find_projects("Alpha", "B")["error"]["code"] == "not_found"  # both filters apply
    assert queries.find_projects()["count"] == 4  # no filter lists everything
    row = queries.find_projects("Alpha Phase 2")["rows"][0]  # alias still matches
    assert row["contract_id"].startswith("CTR-") and row["status"] == "ACTIVE" and row["project_type"] == "A"
