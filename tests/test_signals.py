"""Signals: code notices what the rulebook says must be disclosed, and never decides a value."""

from _evidence import AS_OF, dispatch_calls, evidence_from, penalty_calls, runway_calls

from mrc.agent.config import load_config
from mrc.agent.models import CalcResult, EvidenceItem
from mrc.agent.signals import detect, detect_unused_reservations

CFG = load_config()


def _kinds(signals):
    return sorted(s.kind for s in signals)


def _ev(i, **kw):
    base = dict(id=f"ev_{i}", source_system="erp_sql", source_ref={}, attribute="on_hand_qty",
                entity={"material_id": "M", "store_id": "S"}, value=10.0, unit="kg", as_of=AS_OF, method="t")
    return EvidenceItem(**{**base, **kw})


def test_two_sources_reporting_different_stock_is_a_disagreement_naming_both_values():
    signals = detect(evidence_from(runway_calls()), AS_OF, CFG)
    (dis,) = [s for s in signals if s.kind == "source_disagreement"]
    assert dis.entity == {"material_id": "MAT-0211", "store_id": "STORE-A"}
    assert {(v["source"], v["value"]) for v in dis.values} == {("erp_sql", 358.9), ("excel_files", 310.0)}
    assert dis.summary == "on_hand_qty MAT-0211 STORE-A: erp_sql 358.9 vs excel_files 310"
    assert not hasattr(dis, "value_used") and not hasattr(dis, "rule_applied")  # code reports; the agent decides


def test_sheets_that_state_no_unit_are_one_signal_naming_the_stores():
    (sig,) = [s for s in detect(evidence_from(runway_calls()), AS_OF, CFG) if s.kind == "unit_missing"]
    assert sig.summary == "excel_files quantities for STORE-B, STORE-C state no unit."


def test_open_lines_on_one_order_item_and_date_are_a_possible_duplicate():
    signals = detect(evidence_from(dispatch_calls()), AS_OF, CFG)
    (dup,) = [s for s in signals if s.kind == "possible_duplicate"]
    assert dup.entity == {"material_id": "MAT-0200", "po_id": "PO-4000"}
    assert [v["po_line_id"] for v in dup.values] == ["PO-4000-1", "PO-4000-1-DUP"]
    assert "PO-4000-1 (396)" in dup.summary and "PO-4000-1-DUP (681)" in dup.summary


def test_stale_records_and_old_counts_are_one_signal_per_source_oldest_first():
    signals = detect(evidence_from(dispatch_calls()), AS_OF, CFG)
    (stale,) = [s for s in signals if s.kind == "stale_record"]
    assert stale.values[0]["days_old"] == 21 and stale.values[0]["entity"]["material_id"] == "MAT-0200"  # updated 2026-09-28
    assert "within 7 days" in stale.summary
    old = {s.summary.split()[1]: s for s in signals if s.kind == "old_count"}
    assert set(old) == {"erp_sql", "excel_files"} and "more than 30 days" in old["erp_sql"].summary
    days = [v["days_old"] for v in old["erp_sql"].values]
    assert days == sorted(days, reverse=True) and min(days) > 30


def test_nothing_to_report_for_clean_contract_evidence():
    assert detect(evidence_from(penalty_calls()), AS_OF, CFG) == []


def test_a_difference_within_tolerance_or_across_units_is_not_a_disagreement():
    close = [_ev(1, value=10.0), _ev(2, source_system="excel_files", value=10.0 + CFG.tolerance.quantity / 2)]
    assert [s for s in detect(close, AS_OF, CFG) if s.kind == "source_disagreement"] == []
    mixed_units = [_ev(1, value=1.0, unit="MT"), _ev(2, source_system="excel_files", value=1000.0, unit="kg")]
    assert [s for s in detect(mixed_units, AS_OF, CFG) if s.kind == "source_disagreement"] == []  # needs conversion, not a conflict
    far = [_ev(1, value=10.0), _ev(2, source_system="excel_files", value=11.0)]
    assert _kinds(detect(far, AS_OF, CFG)) == ["source_disagreement"]


def test_one_source_alone_never_disagrees_with_itself():
    twice = [_ev(1, value=10.0), _ev(2, value=99.0)]  # same source reporting the same fact twice
    assert [s for s in detect(twice, AS_OF, CFG) if s.kind == "source_disagreement"] == []


def _reservation(i, rid="RSV-1", project="PRJ-2", qty=70.3, status="ACTIVE", material="M"):
    return _ev(i, attribute="reserved_qty", entity={"material_id": material, "project_id": project, "store_id": "S"},
               value=qty, unit="pcs", detail={"status": status, "reservation_id": rid})


def _waterfall(*items, for_project=None):
    args = {"items": list(items), **({"for_project": for_project} if for_project else {})}
    return CalcResult(id="calc_1", tool="availability_waterfall", args=args, result={})


def _item(material="M", reservations=()):
    return {"material_id": material, "target_uom": "pcs", "stock": [], "reservations": list(reservations)}


def test_a_retrieved_reservation_that_no_calculation_received_is_flagged_not_decided():
    (sig,) = detect_unused_reservations([_reservation(1)], [_waterfall(_item(), for_project="PRJ-1")], CFG)
    assert sig.kind == "reservation_not_used" and sig.entity == {"material_id": "M"}
    assert sig.summary == "M: active reservation(s) retrieved but in no availability calculation: RSV-1 (70.3 pcs, PRJ-2)"
    assert sig.values == [{"reservation_id": "RSV-1", "project_id": "PRJ-2", "qty": 70.3, "unit": "pcs"}]


def test_a_reservation_that_was_passed_is_not_flagged_matched_by_id_or_by_quantity():
    by_id = _item(reservations=[{"reservation_id": "RSV-1", "qty_reserved": 1, "uom": "pcs"}])
    by_qty = _item(reservations=[{"qty_reserved": 70.3, "uom": "pcs", "project_id": "PRJ-2"}])
    for passed in (by_id, by_qty):
        assert detect_unused_reservations([_reservation(1)], [_waterfall(passed, for_project="PRJ-1")], CFG) == []
    wrong_owner = _item(reservations=[{"qty_reserved": 70.3, "uom": "pcs", "project_id": "PRJ-9"}])
    assert len(detect_unused_reservations([_reservation(1)], [_waterfall(wrong_owner, for_project="PRJ-1")], CFG)) == 1


def test_a_later_calculation_that_includes_the_reservation_clears_the_flag():
    first, second = _waterfall(_item()), _waterfall(_item(reservations=[{"reservation_id": "RSV-1"}]))
    assert len(detect_unused_reservations([_reservation(1)], [first], CFG)) == 1
    assert detect_unused_reservations([_reservation(1)], [first, second], CFG) == []


def test_reservations_that_do_not_change_availability_or_have_no_calculation_are_not_flagged():
    calc = _waterfall(_item(), for_project="PRJ-2")
    assert detect_unused_reservations([_reservation(1, project="PRJ-2")], [calc], CFG) == []  # the holder keeps its own
    assert detect_unused_reservations([_reservation(1, status="RELEASED")], [_waterfall(_item())], CFG) == []
    assert detect_unused_reservations([_reservation(1, material="OTHER")], [_waterfall(_item())], CFG) == []  # not calculated
    assert detect_unused_reservations([_reservation(1)], [], CFG) == []
    other_tool = CalcResult(id="calc_1", tool="convert_units", args={"items": [_item()]}, result={})
    assert detect_unused_reservations([_reservation(1)], [other_tool], CFG) == []


def _mail_evidence():
    """ERP open lines for the first eight materials plus every email thread, mapped to evidence the way the agent's loop does."""
    import json

    from mrc.eval.evidence_keys import Retrieved
    from mrc.mcp_servers.emails import queries as em
    from mrc.mcp_servers.erp_sql import queries as eq

    mats = [f"MAT-02{n:02d}" for n in range(0, 8)]
    calls = [("erp_sql", "get_open_pos", {"material_ids": mats}, json.dumps(eq.get_open_pos_bulk(mats)))]
    calls += [("emails", "get_thread", {"thread_id": t["thread_id"]}, json.dumps(em.get_thread(t["thread_id"]))) for t in em._threads()]
    return Retrieved(calls).evidence


def test_supplier_mail_that_gives_another_date_than_the_erp_is_flagged_with_its_cues():
    from mrc.agent.config import load_config
    from mrc.agent.signals import detect

    found = {s.key: s for s in detect(_mail_evidence(), "2026-10-19", load_config()) if s.kind == "supplier_date_differs"}
    assert set(found) == {"PO-4001", "PO-4003", "PO-4006"}  # the confirmations, the offer that ends 'otherwise 4 Nov stands' and the rest are not
    po1 = found["PO-4001"]
    assert [v["date"] for v in po1.values] == ["2026-11-24", "2026-11-24"] and "disregard" in po1.values[0]["cues"]["correction"]
    assert "ERP's promised date (2026-11-10)" in po1.summary and "EML-T005-M1" in po1.summary
    assert found["PO-4003"].values[0]["cues"]["hedging"] == ["tentatively"]  # the hedged week, then the firm correction


def test_a_quoted_old_date_and_a_date_in_the_past_are_not_a_difference():
    from mrc.agent.config import load_config
    from mrc.agent.signals import detect

    quoted = [s for s in detect(_mail_evidence(), "2026-10-19", load_config()) if s.kind == "supplier_date_differs" and s.key == "PO-4001"][0]
    assert all("EML-T005-M2" not in v["message_id"] for v in quoted.values)  # our own message is outbound
    assert "2026-10-17" not in [v["date"] for v in quoted.values]  # 'disregard our mail of 17 Oct': a past date
