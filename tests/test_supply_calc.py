"""Unit tests for supply_calc: pure functions, no data files needed (instructions.md section 4).
Edge cases: zero demand, negative stock, partial deliveries, unit mismatch."""

import asyncio
import json
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mrc.mcp_servers.supply_calc import calculations as calc


def _raises(code, fn, *args, **kwargs):
    with pytest.raises(calc.CalcError) as exc:
        fn(*args, **kwargs)
    assert exc.value.code == code


# ---- convert_units ----------------------------------------------------------

def test_convert_mt_to_kg_and_back():
    assert calc.convert_units(1.5, "MT", "kg")["result"]["qty"] == 1500.0
    assert calc.convert_units(250, "kg", "mt")["result"]["qty"] == 0.25


def test_convert_counts_and_lengths():
    assert calc.convert_units(2, "dozen", "pcs")["result"]["qty"] == 24
    assert calc.convert_units(1000, "mm", "m")["result"]["qty"] == 1.0
    assert calc.convert_units(1, "in", "mm")["result"]["qty"] == 25.4


def test_unknown_unit_raises_not_guesses():
    _raises("unknown_unit", calc.convert_units, 1, "furlong", "m")


def test_cross_dimension_conversion_raises():
    _raises("incompatible_units", calc.convert_units, 1, "kg", "m")
    _raises("incompatible_units", calc.convert_units, 1, "sheet", "pcs")  # no invented sheet size


def test_convert_rejects_non_numbers():
    _raises("invalid_input", calc.convert_units, "ten", "kg", "g")


# ---- days_between -----------------------------------------------------------

def test_calendar_days_end_counted_start_not():
    assert calc.days_between("2026-10-19", "2026-12-01")["result"]["days"] == 43  # QF2 window


def test_working_days_skip_weekends():
    # Mon 19 Oct -> Mon 26 Oct: Tue-Fri + Mon = 5 working days, 7 calendar
    assert calc.days_between("2026-10-19", "2026-10-26", "working")["result"]["days"] == 5
    assert calc.days_between("2026-10-19", "2026-10-26")["result"]["days"] == 7


def test_days_between_same_day_is_zero_and_reversed_is_negative_with_warning():
    assert calc.days_between("2026-10-19", "2026-10-19")["result"]["days"] == 0
    res = calc.days_between("2026-10-26", "2026-10-19")
    assert res["result"]["days"] == -7 and res["warnings"]


def test_days_between_bad_input():
    _raises("invalid_input", calc.days_between, "19/10/2026", "2026-12-01")
    _raises("invalid_input", calc.days_between, "2026-10-19", "2026-12-01", "fortnights")


# ---- explode_requirements ---------------------------------------------------

BOM = [
    {"bom_line_id": "L1", "material_id": "MAT-B", "qty_required": 100, "uom": "kg", "milestone_due": "2026-12-01"},
    {"bom_line_id": "L2", "material_id": "MAT-A", "qty_required": 5, "uom": "pcs", "milestone_due": "2026-11-01"},
    {"bom_line_id": "L3", "material_id": "MAT-B", "qty_required": 0.05, "uom": "MT", "milestone_due": "2026-11-01"},
    {"bom_line_id": "L4", "material_id": "MAT-B", "qty_required": 20, "uom": "kg", "milestone_due": "2026-12-01"},
]


def test_explode_totals_and_phases_per_material():
    rows = {r["material_id"]: r for r in calc.explode_requirements(BOM)["result"]}
    assert rows["MAT-B"]["total_required"] == 170.0  # 100 + 50 (0.05 MT) + 20
    assert [(p["due_date"], p["qty"]) for p in rows["MAT-B"]["phases"]] == [
        ("2026-11-01", 50.0), ("2026-12-01", 120.0)]
    assert rows["MAT-A"]["total_required"] == 5


def test_explode_cutoff_excludes_later_milestones():
    rows = {r["material_id"]: r for r in calc.explode_requirements(BOM, "2026-11-15")["result"]}
    assert rows["MAT-B"]["total_required"] == 50.0
    assert rows["MAT-B"]["excluded_after_cutoff"][0]["qty"] == 100.0


def test_explode_undated_line_included_with_warning_under_cutoff():
    lines = [{"material_id": "M", "qty_required": 3, "uom": "pcs"}]
    res = calc.explode_requirements(lines, "2026-11-15")
    assert res["result"][0]["total_required"] == 3 and res["warnings"]


def test_explode_empty_bom_and_bad_lines():
    assert calc.explode_requirements([])["result"] == []
    _raises("invalid_input", calc.explode_requirements, [{"qty_required": 1, "uom": "kg"}])
    _raises("invalid_input", calc.explode_requirements, [{"material_id": "M", "qty_required": -1, "uom": "kg"}])
    _raises("incompatible_units", calc.explode_requirements, [
        {"material_id": "M", "qty_required": 1, "uom": "kg"}, {"material_id": "M", "qty_required": 1, "uom": "m"}])


# ---- availability_waterfall -------------------------------------------------

# MAT-0211 as erp_sql reports it (QF2 card): usable 1246.5; Excel has STORE-A at 310.0 -> 1197.6
QF2_STOCK_SQL = [
    {"store_id": "STORE-A", "qty_on_hand": 358.9, "qty_quality_hold": 35.9, "uom": "kg"},
    {"store_id": "STORE-B", "qty_on_hand": 295.6, "qty_quality_hold": 0.0, "uom": "kg"},
    {"store_id": "STORE-C", "qty_on_hand": 697.7, "qty_quality_hold": 69.8, "uom": "kg"},
]


def test_waterfall_matches_qf2_ground_truth():
    res = calc.availability_waterfall(QF2_STOCK_SQL, "kg")["result"]
    assert res["usable_now"] == 1246.5
    steps = {s["step"]: s["qty"] for s in res["waterfall"]}
    assert steps["on_hand"] == 1352.2 and steps["quality_hold"] == -105.7

    excel = [dict(QF2_STOCK_SQL[0], qty_on_hand=310.0)] + QF2_STOCK_SQL[1:]
    assert calc.availability_waterfall(excel, "kg")["result"]["usable_now"] == 1197.6


def test_waterfall_converts_mixed_units():
    stock = [{"qty_on_hand": 1, "qty_quality_hold": 0, "uom": "MT"}, {"qty_on_hand": 500, "qty_quality_hold": 0, "uom": "kg"}]
    assert calc.availability_waterfall(stock, "kg")["result"]["usable_now"] == 1500.0


def test_waterfall_unit_mismatch_raises():
    stock = [{"qty_on_hand": 1, "qty_quality_hold": 0, "uom": "pcs"}]
    _raises("incompatible_units", calc.availability_waterfall, stock, "kg")


def test_waterfall_reservations_other_vs_own_vs_released():
    stock = [{"qty_on_hand": 100, "qty_quality_hold": 10, "uom": "kg"}]
    res_rows = [
        {"reservation_id": "R1", "qty_reserved": 20, "uom": "kg", "project_id": "PRJ-1", "status": "ACTIVE"},
        {"reservation_id": "R2", "qty_reserved": 15, "uom": "kg", "project_id": "PRJ-2", "status": "ACTIVE"},
        {"reservation_id": "R3", "qty_reserved": 50, "uom": "kg", "project_id": "PRJ-3", "status": "RELEASED"},
    ]
    r = calc.availability_waterfall(stock, "kg", res_rows, for_project="PRJ-1")["result"]
    assert r["usable_now"] == 75.0 and r["reserved_for_own_project"] == 20.0
    assert [x["reservation_id"] for x in r["reservations_excluded"]] == ["R3"]
    assert calc.availability_waterfall(stock, "kg", res_rows)["result"]["usable_now"] == 55.0  # own not special-cased


def test_waterfall_negative_availability_is_reported_not_clamped():
    stock = [{"qty_on_hand": 10, "qty_quality_hold": 0, "uom": "kg"}]
    res = calc.availability_waterfall(stock, "kg", [{"qty_reserved": 25, "uom": "kg", "project_id": "X"}])
    assert res["result"]["usable_now"] == -15.0 and res["warnings"]


def test_waterfall_negative_stock_and_hold_over_on_hand_warn():
    res = calc.availability_waterfall([{"qty_on_hand": -5, "qty_quality_hold": 0, "uom": "kg"}], "kg")
    assert res["result"]["usable_now"] == -5.0 and res["warnings"]
    res = calc.availability_waterfall([{"qty_on_hand": 5, "qty_quality_hold": 9, "uom": "kg"}], "kg")
    assert any("exceeds on-hand" in w for w in res["warnings"])


def test_waterfall_partial_delivery_counts_only_remainder():
    stock = [{"qty_on_hand": 100, "qty_quality_hold": 0, "uom": "kg"}]
    inbound = [{"po_line_id": "P1", "qty_ordered": 200, "qty_received": 120, "uom": "kg", "promised_date": "2026-11-20"}]
    r = calc.availability_waterfall(stock, "kg", inbound=inbound, needed_by="2026-11-30")["result"]
    assert r["inbound_by_needed_by"] == 80.0 and r["available_by_needed_by"] == 180.0


def test_waterfall_inbound_after_needed_by_and_undated_not_counted():
    stock = [{"qty_on_hand": 0, "qty_quality_hold": 0, "uom": "kg"}]
    inbound = [
        {"po_line_id": "LATE", "qty_ordered": 50, "uom": "kg", "promised_date": "2026-12-05"},
        {"po_line_id": "NODATE", "qty_ordered": 70, "uom": "kg"},
        {"po_line_id": "OK", "qty_ordered": 30, "uom": "kg", "promised_date": "2026-11-20"},
    ]
    res = calc.availability_waterfall(stock, "kg", inbound=inbound, needed_by="2026-11-30")
    r = res["result"]
    assert r["inbound_by_needed_by"] == 30.0
    assert [x["po_line_id"] for x in r["inbound_lines_after_needed_by"]] == ["LATE"]
    assert [x["po_line_id"] for x in r["inbound_lines_undated"]] == ["NODATE"] and res["warnings"]


def test_waterfall_at_risk_inbound_reported_separately():
    stock = [{"qty_on_hand": 10, "qty_quality_hold": 0, "uom": "kg"}]
    inbound = [
        {"qty_ordered": 100, "uom": "kg", "promised_date": "2026-11-20", "at_risk": True},
        {"qty_ordered": 40, "uom": "kg", "promised_date": "2026-11-20"},
    ]
    r = calc.availability_waterfall(stock, "kg", inbound=inbound, needed_by="2026-11-30")["result"]
    assert r["inbound_at_risk"] == 100.0
    assert r["available_by_needed_by"] == 150.0 and r["available_by_needed_by_excl_at_risk_inbound"] == 50.0


def test_waterfall_over_receipt_warns_and_clamps_to_zero():
    inbound = [{"qty_ordered": 10, "qty_received": 12, "uom": "kg", "promised_date": "2026-11-01"}]
    res = calc.availability_waterfall([], "kg", inbound=inbound)
    assert res["result"]["inbound_by_needed_by"] == 0.0 and res["warnings"]


def test_waterfall_empty_everything_is_zero():
    assert calc.availability_waterfall([], "kg")["result"]["available_by_needed_by"] == 0.0


# ---- days_of_cover ----------------------------------------------------------

def test_cover_matches_qf2_ground_truth_range():
    res = calc.days_of_cover(1246.5, requirement_qty=473.7, window_days=43, usable_qty_alt=1197.6)["result"]
    assert res["daily_rate"] == pytest.approx(11.0163, abs=1e-3)
    assert res["days_high"] == pytest.approx(113.15, abs=0.05)
    assert res["days_low"] == pytest.approx(108.71, abs=0.05)
    assert "assumed rate" in res["basis"]


def test_cover_with_explicit_rate_and_alt_rate():
    res = calc.days_of_cover(100, daily_rate=10, daily_rate_alt=20)["result"]
    assert (res["days_low"], res["days_high"]) == (5.0, 10.0)


def test_cover_zero_demand_is_unbounded_not_a_number():
    res = calc.days_of_cover(100, daily_rate=0)
    assert res["result"]["unbounded"] is True and res["result"]["days_high"] is None and res["warnings"]


def test_cover_zero_alt_rate_ignored_with_warning():
    res = calc.days_of_cover(100, daily_rate=10, daily_rate_alt=0)
    assert res["result"]["days_low"] == res["result"]["days_high"] == 10.0 and res["warnings"]


def test_cover_negative_stock_is_zero_days_with_warning():
    res = calc.days_of_cover(-5, daily_rate=2)
    assert res["result"]["days_low"] == 0.0 and res["warnings"]


def test_cover_input_validation():
    _raises("invalid_input", calc.days_of_cover, 100)
    _raises("invalid_input", calc.days_of_cover, 100, daily_rate=5, requirement_qty=10, window_days=2)
    _raises("invalid_input", calc.days_of_cover, 100, requirement_qty=10, window_days=0)
    _raises("invalid_input", calc.days_of_cover, 100, daily_rate=-1)
    _raises("invalid_input", calc.days_of_cover, 100, requirement_qty=10)


# ---- server (stdio) ---------------------------------------------------------

EXPECTED_TOOLS = {"convert_units", "days_between", "explode_requirements", "availability_waterfall", "days_of_cover"}


async def _session_calls():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.supply_calc.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            good = await s.call_tool("convert_units", {"qty": 2, "from_uom": "MT", "to_uom": "kg"})
            bad = await s.call_tool("availability_waterfall", {"stock": [{"qty_on_hand": 1}], "target_uom": "kg"})
            unit = await s.call_tool("convert_units", {"qty": 1, "from_uom": "kg", "to_uom": "m"})
            return tools, json.loads(good.content[0].text), json.loads(bad.content[0].text), json.loads(unit.content[0].text)


def test_server_lists_tools_and_returns_structured_errors():
    tools, good, bad, unit = asyncio.run(_session_calls())
    assert tools == EXPECTED_TOOLS
    assert good["result"]["qty"] == 2000.0
    assert bad["error"]["code"] == "invalid_input"  # malformed row -> error envelope, not a traceback
    assert unit["error"]["code"] == "incompatible_units"
