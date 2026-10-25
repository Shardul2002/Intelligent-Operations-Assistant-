"""Signals: code notices what the rulebook says must be disclosed, and never decides a value."""

from _evidence import AS_OF, dispatch_calls, evidence_from, penalty_calls, runway_calls

from mrc.agent.config import load_config
from mrc.agent.models import EvidenceItem
from mrc.agent.signals import detect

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
