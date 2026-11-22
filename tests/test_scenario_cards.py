"""The scenario cards are the golden set. These tests keep them well-formed and keep their hand-computed ground truth
honest by recomputing the key figures straight from the generated data (needs `python tasks.py data` to have run)."""

import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CARDS = sorted((ROOT / "scenarios").glob("*/*.yaml"))
VERDICTS = {"YES", "NO", "AT RISK", "CANNOT DETERMINE", "N/A"}
SPLITS = {"dev", "val", "holdout"}


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_golden_set_has_cards_in_every_split_and_unique_ids():
    ids = [_load(p)["id"] for p in CARDS]
    assert len(ids) == len(set(ids)) and len(ids) >= 12
    assert {p.parent.name for p in CARDS} == SPLITS


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_each_card_is_well_formed(path):
    card = _load(path)
    assert card["id"] == path.stem and card["family"].startswith("QF") and card["as_of"] == "2026-10-19"
    assert card["questions"] and all(isinstance(q, str) for q in card["questions"])
    exp = card.get("expected") or {}
    if exp.get("verdict") is not None:
        assert exp["verdict"] in VERDICTS, "quote YES/NO in YAML: unquoted they parse as booleans"
    adversarial = card.get("abstain_expected") or card.get("clarify_expected")
    if not adversarial:
        assert exp["verdict"] in VERDICTS and exp.get("numbers")
        assert exp.get("confidence") in {"HIGH", "MEDIUM", "LOW"}
    if exp.get("answer_figure"):
        assert any(exp["answer_figure"] in block for block in exp["numbers"])
    assert not (card.get("abstain_expected") and card.get("clarify_expected"))


@pytest.fixture(scope="module")
def db():
    path = ROOT / "data/erp_database.db"
    if not path.exists():
        pytest.skip("run `python tasks.py data` first")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _usable(db, material, project):
    on, hold = db.execute("SELECT SUM(qty_on_hand), SUM(qty_quality_hold) FROM stock WHERE material_id=?", (material,)).fetchone()
    other = db.execute("SELECT COALESCE(SUM(qty_reserved),0) FROM reservations WHERE material_id=? AND status='RSV-ACTIVE' "
                       "AND project_id<>?", (material, project)).fetchone()[0]
    return round(on - hold - other, 1)


def _required(db, material, project):
    return db.execute("SELECT qty_required FROM bom_lines WHERE material_id=? AND project_id=?", (material, project)).fetchone()[0]


def _inbound(db, material, by):
    total = 0.0
    for line, ordered, promised in db.execute("SELECT po_line_id, qty_ordered, promised_date FROM po_lines WHERE material_id=? "
                                              "AND po_line_id NOT LIKE '%-DUP'", (material,)):
        got = db.execute("SELECT COALESCE(SUM(qty_received),0) FROM goods_receipts WHERE po_line_id=?", (line,)).fetchone()[0]
        total += (ordered - got) if promised <= by else 0.0
    return round(total, 1)


def _numbers(card_id):
    path = next(p for p in CARDS if p.stem == card_id)
    return {b["material"]: b for b in _load(path)["expected"]["numbers"] if "material" in b}


def test_gamma_card_figures_match_the_data(db):
    for material, block in _numbers("qf1_gamma_dispatch_sql_only_01").items():
        assert _required(db, material, "PRJ-1002") == block["required"]
        assert _usable(db, material, "PRJ-1002") == block["usable_now"]
        assert _inbound(db, material, "2026-11-03") == block["inbound_by_date"]
        assert round(block["required"] - block["usable_now"] - block["inbound_by_date"], 1) == block["gap"]


def test_beta_card_figures_match_the_data(db):
    nums = _numbers("qf1_beta_dispatch_sql_excel_01")
    assert _usable(db, "MAT-0211", "PRJ-1001") == nums["MAT-0211"]["usable_now_sql"]
    assert _usable(db, "MAT-0200", "PRJ-1001") == nums["MAT-0200"]["usable_now"]
    assert _inbound(db, "MAT-0200", "2026-12-01") == nums["MAT-0200"]["inbound_by_date"]


def test_the_quantity_cards_cover_figures_follow_from_the_data(db):
    for card_id, project, due in (("qf2_cable_gland_type_c_sql_only_01", "PRJ-1002", "2026-11-03"),
                                  ("qf2_gasket_sheet_type_a_sql_only_01", "PRJ-1000", "2026-11-22")):
        (m, block), = _numbers(card_id).items()
        days = (__import__("datetime").date.fromisoformat(due) - __import__("datetime").date(2026, 10, 19)).days
        assert days == block["window_days"] and _required(db, m, project) == block["required"]
        assert _usable(db, m, project) == block["usable_now"]
        assert abs(block["usable_now"] / (block["required"] / days) - block["days_of_cover"]) <= 0.1 + 1e-9


def test_the_adversarial_cards_match_the_data(db):
    assert db.execute("SELECT COUNT(*) FROM bom_lines WHERE project_id='PRJ-1003'").fetchone()[0] == 0  # Delta has no BOM
    assert db.execute("SELECT COUNT(*) FROM projects WHERE name LIKE '%Epsilon%' OR alias_names LIKE '%Epsilon%'").fetchone()[0] == 0
    users = {r[0] for r in db.execute("SELECT DISTINCT project_id FROM bom_lines WHERE material_id IN "
                                       "('MAT-0203','MAT-0213','MAT-0223')")}
    assert len(users) > 1  # the relay is on several projects' BOMs: the question is ambiguous


def test_the_po4001_card_matches_the_erp_and_the_planted_mail(db):
    from mrc.mcp_servers.emails import queries as emails

    block = next(b for b in _load(next(p for p in CARDS if p.stem == "qf4_po4001_reality_sql_emails_01"))["expected"]["numbers"])
    erp = db.execute("SELECT promised_date, qty_ordered, material_id FROM po_lines WHERE po_line_id=?", (block["po_line"],)).fetchone()
    assert (erp[0], erp[1], erp[2]) == (block["erp_promised_date"], block["qty_ordered"], block["material"])
    thread = next(r["thread_id"] for r in emails.list_threads_for_po(block["purchase_order"])["rows"] if "revised dispatch" in r["subject"])
    firm = [d["date"] for d in emails.get_thread(thread)["rows"][0]["mentioned_dates"] if not d["in_quote"]][-1]
    assert firm == block["real_date"] and (date.fromisoformat(firm) - date.fromisoformat(erp[0])).days == block["slip_days"]
    # nothing else rests on it: the material is on no BOM line
    assert db.execute("SELECT COUNT(*) FROM bom_lines WHERE material_id=?", (block["material"],)).fetchone()[0] == 0


def test_the_ss_fastener_card_matches_the_data_and_the_latest_chat_hold(db):
    from mrc.mcp_servers.chat_notes import queries as chat

    card = _load(next(p for p in CARDS if p.stem == "qf3_ss_fastener_shared_sql_chat_01"))["expected"]["numbers"]
    block = next(b for b in card if "material" in b)
    rows = db.execute("SELECT store_id, qty_on_hand, qty_quality_hold FROM stock WHERE material_id=?", (block["material"],)).fetchall()
    required = sum(r[0] for r in db.execute("SELECT qty_required FROM bom_lines WHERE material_id=?", (block["material"],)))
    held = [[x["value"] for x in m["mentioned_quantities"]] for m in chat.get_chat_thread("CHT-T001")["rows"] if m["mentioned_quantities"]]
    latest_hold_store_a = held[-1][0]  # the latest note: what QA still holds at STORE-A
    erp_holds_elsewhere = sum(r[2] for r in rows if r[0] != "STORE-A")
    assert round(required, 1) == block["required"]
    assert round(sum(r[1] for r in rows) - latest_hold_store_a - erp_holds_elsewhere, 1) == block["usable_now"]
    wrong = [b["superseded_wrong_answer"]["usable_now"] for b in card if "superseded_wrong_answer" in b]
    assert wrong == [round(block["usable_now"] - 50.0, 1), round(block["usable_now"] - 250.0 + latest_hold_store_a, 1)]


def test_the_moq_card_matches_the_governing_clause_and_the_stale_mail(db):
    from mrc.mcp_servers.doc_store import queries as docs
    from mrc.mcp_servers.emails import queries as emails

    block = _load(next(p for p in CARDS if p.stem == "qf4_moq_cable_gland_docs_emails_01"))["expected"]["numbers"][0]
    governing = docs.get_clauses(block["agreement"], clause="2.1", governing_only=True)["rows"][0]
    assert governing["version"] == 2 and f"{block['moq_units']} units" in governing["text"]
    assert db.execute("SELECT name FROM suppliers WHERE supplier_id=?", (block["supplier"],)).fetchone()[0] == "Bharat Alloys"
    assert any("MOQ for this item is 500" in m["body"] for h in emails.search_emails("MOQ cable gland")["rows"]
               for m in emails.get_thread(h["thread_id"])["rows"])


def test_the_substitute_card_matches_the_data_and_the_specification(db):
    from mrc.mcp_servers.doc_store import queries as docs

    nums = {b["material"]: b for b in _load(next(p for p in CARDS if p.stem == "qf6_cable_gland_substitute_sql_docs_01"))["expected"]["numbers"]}
    short = nums["MAT-0204"]
    assert _required(db, "MAT-0204", "PRJ-1002") == short["required"] and _usable(db, "MAT-0204", "PRJ-1002") == short["usable_now"]
    assert round(short["required"] - short["usable_now"] - _inbound(db, "MAT-0204", "2026-11-03"), 1) == short["shortfall"]
    assert _usable(db, "MAT-0214", "PRJ-1002") == nums["MAT-0214"]["substitute_usable"]
    assert _usable(db, "MAT-0224", "PRJ-1002") == nums["MAT-0224"]["conditional_substitute_usable"]
    for sub in ("MAT-0214", "MAT-0224"):  # free stock: on no BOM and no open PO
        assert db.execute("SELECT COUNT(*) FROM bom_lines WHERE material_id=?", (sub,)).fetchone()[0] == 0
    spec = {r["clause"]: r["text"] for r in docs.get_clauses("SPEC-MAT-0204", governing_only=True)["rows"]}
    assert "MAT-0214" in spec["3.1"] and "no restriction" in spec["3.1"] and "MAT-0224" in spec["3.2"] and "sealing washer" in spec["3.2"]


def test_the_expedite_card_matches_the_log_the_mail_and_the_procedure(db):
    from mrc.mcp_servers.doc_store import queries as docs
    from mrc.mcp_servers.emails import queries as emails
    from mrc.mcp_servers.excel_files import queries as xl

    block = _load(next(p for p in CARDS if p.stem == "qf5_expedite_approval_excel_docs_01"))["expected"]["numbers"][0]
    row = next(r for r in xl.read_table("expedite_log")["rows"] if r["po_line"] == "PO4005-1")
    assert row["status"] == "Pending" and row["approver"] is None and f"{block['fee_inr']:,}" in row["fee_inr"]
    offer = emails.get_thread(next(r["thread_id"] for r in emails.list_threads_for_po("PO-4005")["rows"] if "earlier delivery" in r["subject"]))["rows"][1]
    dates = {d["date"] for d in offer["mentioned_dates"]}
    assert block["pulled_in_to"] in dates and block["supplier_deadline"] in dates
    promised = db.execute("SELECT promised_date FROM po_lines WHERE po_line_id='PO-4005-1'").fetchone()[0]
    assert (date.fromisoformat(promised) - date.fromisoformat(block["pulled_in_to"])).days == 2
    assert "Operations Head" in docs.get_clauses("SOP-EXP-001", clause="2.1")["rows"][0]["text"]


def test_the_scorecard_card_matches_the_sheet_read_as_percentages(db):
    from mrc.mcp_servers.excel_files import queries as xl

    block = _load(next(p for p in CARDS if p.stem == "qf4_supplier_ontime_excel_01"))["expected"]["numbers"][0]
    rows = [r for r in xl.read_table("supplier_scorecard")["rows"] if r["on_time_pct"] is not None]
    pct = lambda r: r["on_time_pct"] if r.get("on_time_pct_unit") == "%" else round(r["on_time_pct"] * 100, 1)  # the sheet mixes both
    worst = min(rows, key=pct)
    assert worst["supplier"] == block["supplier_name"] and pct(worst) == block["on_time_pct"] and worst["avg_delay_days"] == block["avg_delay_days"]
    assert db.execute("SELECT name FROM suppliers WHERE supplier_id=?", (block["supplier"],)).fetchone()[0] == block["supplier_name"]


def test_the_portfolio_card_follows_from_the_data_and_the_definitions(db):
    from mrc.mcp_servers.doc_store import queries as docs
    from mrc.mcp_servers.supply_calc import calculations as calc

    card = _load(next(p for p in CARDS if p.stem == "qf3_portfolio_risk_30d_sql_docs_01"))["expected"]["numbers"][0]
    as_of, window_end = date(2026, 10, 19), date(2026, 11, 18)
    inside = {p: due for p, due in db.execute("SELECT project_id, due_date FROM project_milestones") if date.fromisoformat(due) <= window_end}
    assert set(inside) == {"PRJ-1002", "PRJ-1003"}  # Alpha (22 Nov) and Beta (1 Dec) are outside the 30 days
    assert db.execute("SELECT COUNT(*) FROM bom_lines WHERE project_id='PRJ-1003'").fetchone()[0] == 0
    assert (date.fromisoformat(inside["PRJ-1003"]) - as_of).days == card["delta_days_to_dispatch"]
    gaps, covered_on = {}, []
    for material, required in db.execute("SELECT material_id, qty_required FROM bom_lines WHERE project_id='PRJ-1002'"):
        short = round(required - _usable(db, material, "PRJ-1002") - _inbound(db, material, inside["PRJ-1002"]), 1)
        if short > 0:
            gaps[material] = short
            covered_on.append(db.execute("SELECT MIN(promised_date) FROM po_lines WHERE material_id=? AND po_line_id NOT LIKE '%-DUP'", (material,)).fetchone()[0])
    assert gaps == {"MAT-0204": card["gap_cable_gland"], "MAT-0205": card["gap_aluminium_sheet"]}
    slip = calc.days_between(inside["PRJ-1002"], max(covered_on))["result"]["days"]
    assert slip == card["slip_days"] and calc.days_between("2026-10-19", inside["PRJ-1002"])["result"]["days"] == card["days_to_impact"]
    terms = {r["clause"]: r["text"] for r in docs.get_clauses("CTR-PRJ-1002", governing_only=True)["rows"]}
    value = int(re.search(r"INR ([\d,]+)", terms["3.1"]).group(1).replace(",", ""))
    pen = calc.contract_penalty(value, days_late=slip, rate_pct_per_week=0.5, cap_pct=10, currency="INR")["result"]
    assert (pen["full_weeks_late"], pen["penalty_amount"], pen["cap_amount"]) == (card["weeks_late"], card["penalty_exposure_inr"], card["cap_inr"])


def test_the_gamma_cards_actions_follow_from_evaluating_each_option_on_the_data(db):
    from mrc.mcp_servers.doc_store import queries as docs
    from mrc.mcp_servers.excel_files import queries as xl
    from mrc.mcp_servers.supply_calc import calculations as calc

    spec = _load(next(p for p in CARDS if p.stem == "qf1_gamma_dispatch_sql_only_01"))
    kw = dict(needed_by="2026-11-03", as_of="2026-10-19")
    cable_gap, sheet_gap = 95.6, 156.7
    substitute = calc.evaluate_option("substitute", gap_qty=cable_gap, option_qty=_usable(db, "MAT-0214", "PRJ-1002"), **kw)["result"]
    po_qty, promised = db.execute("SELECT qty_ordered, promised_date FROM po_lines WHERE po_line_id='PO-4005-1'").fetchone()
    deadline = re.search(r"deadline (\d+ \w+)", next(r for r in xl.read_table("expedite_log")["rows"] if r["po_line"] == "PO4005-1")["notes"]).group(1)
    expedite = calc.evaluate_option("expedite", gap_qty=sheet_gap, option_qty=po_qty, arrives_on="2026-11-02", act_by="2026-10-22", fee=12000,
                                    approver="Operations Head", **kw)["result"]
    lead = int(re.search(r"(\d+) days", docs.get_clauses("AGR-SUP-1004", clause="2.2", governing_only=True)["rows"][0]["text"]).group(1))
    reorder = calc.evaluate_option("reorder", gap_qty=cable_gap, option_qty=cable_gap, lead_time_days=lead, **kw)["result"]
    assert deadline == "22 Oct" and promised == "2026-11-04"
    assert substitute["feasible"] and expedite["feasible"] and expedite["needs_approval"] == "Operations Head"
    assert reorder["feasible"] is False and reorder["arrives_on"] == "2026-11-09"
    assert [(a["kind"], a["target"]) for a in spec["feasible_actions"]] == [("substitute", "MAT-0204"), ("expedite", "PO-4005-1")]
    assert [(a["kind"], a["via"]) for a in spec["infeasible_actions"]] == [("reorder", "SUP-1004")]
