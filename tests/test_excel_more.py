"""The supplier scorecard and the expedite log read through excel_files (general tables), and the facts they share with the ERP,
mail, chat and documents. Needs `python tasks.py data` to have run."""

import re
import sqlite3
from pathlib import Path

import pytest

from mrc.mcp_servers.chat_notes import queries as chat
from mrc.mcp_servers.doc_store import queries as docs
from mrc.mcp_servers.emails import queries as emails
from mrc.mcp_servers.excel_files import queries as xl

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def db():
    path = ROOT / "data/erp_database.db"
    if not path.exists() or not (ROOT / "data/excel/supplier_scorecard.xlsx").exists():
        pytest.skip("run `python tasks.py data` first")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _by(rows, field, value):
    return next(r for r in rows if r.get(field) == value)


def test_the_title_row_and_merged_group_labels_are_skipped_to_find_the_header(db):
    p = xl.profile_sheet("supplier_scorecard")["rows"][0]
    assert p["layout"] == "general table" and p["header_row"] == 3 and p["data_start_row"] == 4
    assert [c["canonical"] for c in p["columns"]][:5] == ["supplier", "supplier_id", "pos_delivered", "on_time_pct", "avg_delay_days"]
    assert {c["canonical"] for c in p["columns"] if c["hidden"]} == {"internal_score"} and "A2:B2" in p["merged_ranges"]


def test_the_scorecard_comes_back_normalised_with_what_was_assumed_listed(db):
    res = xl.read_table("supplier_scorecard")
    rows = res["rows"]
    assert len(rows) == 8 and all("internal_score" not in r for r in rows)  # the hidden column is not read
    larsen, siddharth, apex = _by(rows, "supplier", "L&T Elec"), _by(rows, "supplier", "Siddharth Fasteners"), _by(rows, "supplier", "Apex Cables")
    assert (larsen["on_time_pct"], larsen["on_time_pct_unit"]) == (95.0, "%") and siddharth["on_time_pct"] == 0.71
    assert (apex["avg_delay_days"], apex["avg_delay_days_unit"]) == (3.2, "d")
    assert siddharth["supplier_id"] is None and _by(rows, "supplier", "KAV8")["on_time_pct"] is None
    warnings = " ".join(res["warnings"])
    assert "hidden column(s) I" in warnings and "mixes percent values" in warnings and "DD/MM/YYYY" in warnings


def test_the_expedite_log_names_its_hidden_sheet_and_reads_it_by_name(db):
    res = xl.read_table("expedite_log")
    assert res["count"] == 5 and any("hidden sheet(s) not read: Archive 2025" in w for w in res["warnings"])
    assert xl.read_table("expedite_log", sheet="Archive 2025")["count"] == 2
    hit = next(r for r in xl.search_cells("PO 3412")["rows"])
    assert hit["hidden_sheet"] is True and hit["sheet"] == "Archive 2025"


def test_material_ids_are_ignored_on_a_general_table_and_the_stock_sheets_are_unchanged(db):
    res = xl.read_table("supplier_scorecard", material_ids=["MAT-0200"])
    assert res["count"] == 8 and any("material_ids ignored" in w for w in res["warnings"])
    assert xl.read_table("stores_stock_STORE-A")["count"] == 25


def test_the_scorecard_still_scores_larsen_high_while_the_erp_and_the_mail_show_slips(db):
    larsen = _by(xl.read_table("supplier_scorecard")["rows"], "supplier", "L&T Elec")
    assert larsen["on_time_pct"] == 95.0 and larsen["last_reviewed"] == "2026-06-30"
    assert db.execute("SELECT COUNT(*) FROM po_line_date_history WHERE po_line_id='PO-4001-1'").fetchone()[0] >= 1
    thread = emails.get_thread(next(r["thread_id"] for r in emails.list_threads_for_po("PO-4001")["rows"] if "revised dispatch" in r["subject"]))
    assert "2026-11-24" in [d["date"] for d in thread["rows"][0]["mentioned_dates"]]


def test_a_supplier_with_no_history_has_blank_figures_not_zeros(db):
    kav = _by(xl.read_table("supplier_scorecard")["rows"], "supplier", "KAV8")
    assert kav["pos_delivered"] is None and kav["avg_delay_days"] is None and "no history" in kav["comment"]


def test_the_log_records_an_approval_above_the_approvers_authority_and_one_pending_expedite(db):
    rows = xl.read_table("expedite_log")["rows"]
    over = _by(rows, "po_line", "PO3991-1")
    band = int(re.search(r"Up to INR ([\d,]+) \| Planning Manager", docs.get_clauses("SOP-EXP-001", clause="2.1")["rows"][0]["text"]).group(1).replace(",", ""))
    assert over["approver"] == "Planning Manager" and over["status"] == "Approved" and int(over["fee_inr"].split()[-1].replace(",", "")) > band
    pending = _by(rows, "po_line", "PO4005-1")
    assert pending["status"] == "Pending" and pending["approver"] is None and pending["approved_on"] is None
    assert pending["fee_inr"] == "INR 12,000" and "22 Oct" in pending["notes"]


def test_the_pending_expedite_agrees_with_the_chat_the_mail_and_the_agreement(db):
    assert "no answer" in chat.get_chat_thread("CHT-T005")["rows"][-1]["text"]
    mail = " ".join(m["body"] for r in emails.list_threads_for_po("PO-4005")["rows"] for m in emails.get_thread(r["thread_id"])["rows"])
    assert "INR 12,000" in mail and "22 Oct" in mail and "stands" in mail
    assert "INR 12,000" in docs.get_clauses("AGR-SUP-1005", clause="3.1", governing_only=True)["rows"][0]["text"]
