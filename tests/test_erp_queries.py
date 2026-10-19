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
