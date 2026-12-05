"""Evidence mappers: tool results become Evidence Items by code, per tool (not per scenario)."""

import json

from _evidence import dispatch_calls, evidence_from, penalty_calls, runway_calls

from mrc.agent.mappers import EvidenceFactory, map_result, parse_terms


def _by(evidence, attribute):
    return [e for e in evidence if e.attribute == attribute]


def test_every_item_has_a_unique_id_and_points_back_at_its_tool_call():
    evidence = evidence_from(runway_calls())
    assert len({e.id for e in evidence}) == len(evidence) and all(e.tool_call_span == "span" for e in evidence)


def test_stock_rows_become_on_hand_and_hold_items_in_their_own_unit():
    evidence = evidence_from(runway_calls())
    on_hand = {(e.source_system, e.entity["store_id"]): (e.value, e.unit) for e in _by(evidence, "on_hand_qty")}
    assert on_hand[("erp_sql", "STORE-A")] == (358.9, "kg") and on_hand[("excel_files", "STORE-A")] == (310.0, "kg")
    assert on_hand[("excel_files", "STORE-B")][1] is None  # the sheet states no unit; the mapper does not invent one


def test_excel_items_carry_the_parse_warnings_and_cell_location():
    item = next(e for e in _by(evidence_from(runway_calls()), "on_hand_qty") if e.source_system == "excel_files")
    assert item.warnings and item.source_ref["workbook"].startswith("stores_stock_") and "row" in item.source_ref


def test_open_po_items_keep_ordered_received_and_date():
    lines = {e.entity["po_line_id"]: e for e in _by(evidence_from(dispatch_calls()), "open_po_qty")}
    assert lines["PO-4000-1"].value == 396.0 and lines["PO-4000-1"].detail["qty_received"] == 171.1
    assert lines["PO-4000-1-DUP"].detail["promised_date"] == lines["PO-4000-1"].detail["promised_date"]


def test_only_governing_clauses_are_parsed_into_terms():
    evidence = evidence_from(penalty_calls())
    parsed = [e for e in evidence if e.method == "clause_parse"]
    assert {e.attribute for e in parsed} == {"contract_dispatch_date", "contract_value", "penalty_schedule", "penalty_cap_pct"}
    assert all(e.detail["status"] == "governing" for e in parsed)
    assert next(e for e in parsed if e.attribute == "contract_dispatch_date").value == "2026-11-22"
    superseded = [e for e in _by(evidence, "contract_clause") if e.detail["status"] != "governing"]
    assert superseded  # the superseded text is kept as evidence...
    assert not any(e.method == "clause_parse" and e.detail["status"] != "governing" for e in evidence)  # ...never turned into terms


def test_penalty_table_text_is_read_into_a_schedule():
    text = "4.1 Delay Damages ...\nWeeks late (full weeks)\nDamages (% of Contract Value, cumulative)\n1\n0.5%\n2\n1%\n5 or more\n5%"
    ((attribute, schedule, _),) = parse_terms("4.1", text)
    assert attribute == "penalty_schedule"
    assert schedule == [{"min_weeks": 1, "pct": 0.5}, {"min_weeks": 2, "pct": 1.0}, {"min_weeks": 5, "pct": 5.0}]
    assert parse_terms("4.1", "Delay Damages: damages of 0.5% of the Contract Value for each full week.") == [
        ("penalty_rate_pct_per_week", 0.5, "%")]
    assert parse_terms("9.9", "anything") == []
    by_row = """4.1 Delay Damages ...
Weeks late (full weeks) Damages (% of Contract Value, cumulative)
1 0.5%
2 1%
5 or more 5%"""
    assert parse_terms("4.1", by_row) == [("penalty_schedule", schedule, "%")]


def test_errors_unknown_tools_and_bad_json_give_no_evidence():
    f = EvidenceFactory()
    error = json.dumps({"source_id": "erp_sql", "error": {"code": "not_found", "message": "x"}})
    assert map_result(f, "erp_sql", "get_bom", {}, error, "s") == []
    assert map_result(f, "erp_sql", "no_such_tool", {}, json.dumps({"rows": [1]}), "s") == []
    assert map_result(f, "erp_sql", "get_bom", {}, "not json", "s") == []
