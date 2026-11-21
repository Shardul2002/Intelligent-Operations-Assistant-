"""The rest of the document source (supplier agreements, approved supplier list, specifications, procedure, hold notices) read
through doc_store, and the numbers the emails and chat share with them. Needs `python tasks.py data` to have run."""

import re
import sqlite3
from pathlib import Path

import pytest

from mrc.mcp_servers.chat_notes import queries as chat
from mrc.mcp_servers.doc_store import queries as docs
from mrc.mcp_servers.emails import queries as emails

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def db():
    path = ROOT / "data/erp_database.db"
    if not path.exists() or len(list((ROOT / "data/docs").glob("*"))) < 24:
        pytest.skip("run `python tasks.py data` first")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _gov(doc_id, clause):
    return docs.get_clauses(doc_id, clause=clause, governing_only=True)["rows"][0]["text"]


def test_the_set_is_24_documents_of_six_kinds(db):
    loaded = docs._load_all()
    assert len(loaded) == 24
    assert {docs._doc_type(d["contract_id"]) for d in loaded} == set(docs.DOC_TYPES.values())
    assert sum(d["contract_id"].startswith("AGR-") for d in loaded) == 9 and sum(d["contract_id"].startswith("SPEC-") for d in loaded) == 4


def test_a_project_supplier_or_material_id_finds_that_entitys_documents(db):
    assert docs.list_versions("SUP-1004")["rows"][0]["contract_id"] == "AGR-SUP-1004"
    assert docs.list_versions("MAT-0204")["rows"][0]["doc_type"] == "material specification"
    assert docs.list_versions("PRJ-1000")["rows"][0]["doc_type"] == "customer contract"
    assert docs.list_versions("SOP-EXP-001")["count"] == 1


def test_agreement_lead_times_agree_with_the_erp(db):
    for sup, lead in db.execute("SELECT supplier_id, default_lead_time_days FROM suppliers"):
        assert f"{lead} days" in _gov(f"AGR-{sup}", "2.2")


def test_an_amendment_lowers_the_moq_and_the_suppliers_mail_still_quotes_the_old_one(db):
    assert "200 units" in _gov("AGR-SUP-1004", "2.1")
    old = docs.get_clauses("AGR-SUP-1004", clause="2.1", version=1)["rows"][0]
    assert "500 units" in old["text"] and old["status"] == "superseded_by_v2"
    hits = emails.search_emails("MOQ cable gland extra quantity")["rows"]  # the quote is about a new order, so it names no PO
    mail = " ".join(m["body"] for h in hits for m in emails.get_thread(h["thread_id"])["rows"])
    assert "MOQ for this item is 500" in mail  # the supplier's rep quotes the superseded figure


def test_the_expedite_fee_in_an_agreement_matches_or_differs_from_the_mail_as_planted(db):
    fee = lambda sup: int(re.search(r"INR ([\d,]+)", _gov(f"AGR-{sup}", "3.1")).group(1).replace(",", ""))
    mail = lambda po: " ".join(m["body"] for r in emails.list_threads_for_po(po)["rows"] for m in emails.get_thread(r["thread_id"])["rows"])
    assert fee("SUP-1005") == 12_000 and "INR 12,000" in mail("PO-4005")  # agrees
    assert fee("SUP-1007") == 8_000 and "INR 8,500" in mail("PO-4007")    # differs: DOC-005


def test_the_approved_supplier_list_marks_an_approval_lapsed_that_the_erp_still_shows(db):
    text = " ".join(r["text"] for r in docs.get_clauses("ASL-0001", governing_only=True)["rows"])
    assert "SUP-1007 (approval lapsed 2026-09-30, re-audit pending)" in text
    assert db.execute("SELECT is_approved FROM material_approved_suppliers WHERE material_id='MAT-0222' AND supplier_id='SUP-1007'").fetchone()[0] == 1


def test_specifications_list_substitutes_with_their_conditions(db):
    cable = " ".join(r["text"] for r in docs.get_clauses("SPEC-MAT-0204", governing_only=True)["rows"])
    assert "MAT-0214" in cable and "approved substitute, no restriction" in cable and "sealing washer" in cable
    plate = {r["clause"]: r["text"] for r in docs.get_clauses("SPEC-MAT-0211", governing_only=True)["rows"]}
    assert "NOT an approved substitute" in plate["3.2"] and "MAT-0221" in plate["3.2"] and "mill test certificate" in plate["3.1"]


def test_the_hold_notice_release_governs_and_matches_the_chat_while_the_erp_shows_none(db):
    assert "40 pcs" in _gov("QHN-0001", "1.1") and docs.get_clauses("QHN-0001", version=1)["rows"][0]["status"] == "superseded_by_v2"
    latest = [[x["value"] for x in m["mentioned_quantities"]] for m in chat.get_chat_thread("CHT-T001")["rows"] if m["mentioned_quantities"]][-1]
    assert latest == [40.0]
    assert db.execute("SELECT qty_quality_hold FROM stock WHERE material_id='MAT-0222' AND store_id='STORE-A'").fetchone()[0] == 0.0
    assert "released" in _gov("QHN-0002", "1.1").lower()


def test_the_procedure_names_who_approves_an_expedite_fee_by_band(db):
    table = _gov("SOP-EXP-001", "2.1")
    assert re.search(r"INR 10,001 to INR 50,000 \| Operations Head", table) and "Up to INR 10,000 | Planning Manager" in table
    assert "before the deadline stated by the supplier" in _gov("SOP-EXP-001", "2.2")


def test_search_finds_the_new_kinds():
    ids = {r["contract_id"] for r in docs.search_docs("minimum order quantity")["rows"]}
    assert any(i.startswith("AGR-") for i in ids)
    assert any(r["contract_id"].startswith("SPEC-") for r in docs.search_docs("approved substitute")["rows"])
