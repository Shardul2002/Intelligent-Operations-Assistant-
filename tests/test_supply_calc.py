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


def test_waterfall_refuses_a_reservation_without_project_id_when_for_project_is_set():
    stock = [{"qty_on_hand": 100, "qty_quality_hold": 0, "uom": "kg"}]
    no_owner = [{"qty_reserved": 20, "uom": "kg", "status": "ACTIVE"}]
    _raises("invalid_input", calc.availability_waterfall, stock, "kg", no_owner, for_project="PRJ-1")
    assert calc.availability_waterfall(stock, "kg", no_owner)["result"]["usable_now"] == 80.0  # no for_project: nothing to confuse
    released = [{"qty_reserved": 20, "uom": "kg", "status": "RELEASED"}]  # a released row is not counted, so its owner is moot
    assert calc.availability_waterfall(stock, "kg", released, for_project="PRJ-1")["result"]["usable_now"] == 100.0


def test_bulk_waterfall_equals_one_call_per_material_and_keeps_order():
    a = {"material_id": "A", "target_uom": "kg", "stock": QF2_STOCK_SQL}
    b = {"material_id": "B", "target_uom": "pcs", "stock": [{"qty_on_hand": 10, "qty_quality_hold": 2, "uom": "dozen"}],
         "inbound": [{"material_id": "B", "qty_ordered": 50, "qty_received": 20, "uom": "pcs", "promised_date": "2026-11-01"}]}
    out = calc.availability_waterfall_bulk([a, b], needed_by="2026-11-30")
    mats = out["result"]["materials"]
    assert [m["material_id"] for m in mats] == ["A", "B"] and out["location"] == "availability_waterfall"
    for item, m in zip([a, b], mats):
        single = calc.availability_waterfall(item["stock"], item["target_uom"], item.get("reservations"),
                                             item.get("inbound"), "2026-11-30")["result"]
        assert {k: v for k, v in m.items() if k != "material_id"} == single
    assert mats[1]["usable_now"] == 96.0 and mats[1]["available_by_needed_by"] == 126.0  # 10 - 2 dozen = 96 pcs, + 30 remaining


def test_bulk_waterfall_applies_for_project_to_every_item_and_names_a_bad_item():
    stock = [{"qty_on_hand": 100, "qty_quality_hold": 0, "uom": "kg"}]
    own = {"material_id": "A", "qty_reserved": 20, "uom": "kg", "project_id": "PRJ-1"}
    other = {"material_id": "B", "qty_reserved": 20, "uom": "kg", "project_id": "PRJ-2"}
    items = [{"material_id": "A", "target_uom": "kg", "stock": stock, "reservations": [own]},
             {"material_id": "B", "target_uom": "kg", "stock": stock, "reservations": [other]}]
    mats = calc.availability_waterfall_bulk(items, for_project="PRJ-1")["result"]["materials"]
    assert [m["usable_now"] for m in mats] == [100.0, 80.0]  # own stays available, another project's is deducted
    items[1]["reservations"] = [{"material_id": "B", "qty_reserved": 20, "uom": "kg"}]
    with pytest.raises(calc.CalcError) as exc:
        calc.availability_waterfall_bulk(items, for_project="PRJ-1")
    assert exc.value.code == "invalid_input" and "items[1] (B)" in exc.value.message and "project_id" in exc.value.message


def test_bulk_waterfall_refuses_malformed_items_and_keeps_the_error_code():
    ok = {"material_id": "A", "target_uom": "kg", "stock": []}
    _raises("invalid_input", calc.availability_waterfall_bulk, [])
    _raises("invalid_input", calc.availability_waterfall_bulk, [{"target_uom": "kg", "stock": []}])
    _raises("invalid_input", calc.availability_waterfall_bulk, [ok, ok])  # same material twice
    _raises("invalid_input", calc.availability_waterfall_bulk, [{"material_id": "A", "stock": []}])  # no target_uom
    _raises("invalid_input", calc.availability_waterfall_bulk, [{"material_id": "A", "target_uom": "kg"}])  # no stock list
    with pytest.raises(calc.CalcError) as exc:
        calc.availability_waterfall_bulk([ok, {"material_id": "B", "target_uom": "kg", "stock": [{"qty_on_hand": 1, "uom": "m"}]}])
    assert exc.value.code == "incompatible_units" and "items[1] (B)" in exc.value.message


def test_bulk_waterfall_warnings_name_their_material():
    items = [{"material_id": "A", "target_uom": "kg", "stock": [{"qty_on_hand": 5, "qty_quality_hold": 9, "uom": "kg"}]},
             {"material_id": "B", "target_uom": "kg", "stock": [{"qty_on_hand": 5, "qty_quality_hold": 0, "uom": "kg"}]}]
    warnings = calc.availability_waterfall_bulk(items)["warnings"]
    assert len(warnings) == 2 and all(w.startswith("A: ") for w in warnings)  # hold > on-hand, and usable < 0; B has none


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


# ---- contract_penalty -------------------------------------------------------

# Alpha's governing terms (amendment v2): cumulative table, 5% cap, INR 24,000,000 (scenario card qf1_alpha_penalty_sql_docs_01)
ALPHA_SCHEDULE = [{"min_weeks": 1, "pct": 0.5}, {"min_weeks": 2, "pct": 1.0}, {"min_weeks": 3, "pct": 2.0},
                  {"min_weeks": 4, "pct": 3.5}, {"min_weeks": 5, "pct": 5.0}]
ALPHA_VALUE = 24_000_000


def test_penalty_matches_qf1_card_governing_and_superseded_answers():
    gov = calc.contract_penalty(ALPHA_VALUE, weeks_late=3, schedule=ALPHA_SCHEDULE, cap_pct=5.0, currency="INR")["result"]
    assert gov["penalty_pct"] == 2.0 and gov["penalty_amount"] == 480_000.0 and gov["cap_amount"] == 1_200_000.0
    old = calc.contract_penalty(ALPHA_VALUE, weeks_late=3, rate_pct_per_week=0.5, cap_pct=10.0)["result"]
    assert old["penalty_pct"] == 1.5 and old["penalty_amount"] == 360_000.0  # the wrong answer from v1 alone


def test_penalty_days_late_counts_full_weeks_only():
    res = calc.contract_penalty(ALPHA_VALUE, days_late=20, schedule=ALPHA_SCHEDULE)
    assert res["result"]["full_weeks_late"] == 2 and res["result"]["penalty_amount"] == 240_000.0 and res["warnings"]
    assert calc.contract_penalty(ALPHA_VALUE, days_late=21, schedule=ALPHA_SCHEDULE)["result"]["full_weeks_late"] == 3
    assert calc.contract_penalty(ALPHA_VALUE, days_late=21, schedule=ALPHA_SCHEDULE)["warnings"] == []


def test_penalty_schedule_open_ended_top_band_and_cap():
    res = calc.contract_penalty(ALPHA_VALUE, weeks_late=12, schedule=ALPHA_SCHEDULE, cap_pct=5.0)["result"]
    assert res["penalty_pct"] == 5.0 and res["penalty_amount"] == 1_200_000.0 and res["cap_applied"] is False
    # a cap below the band's value binds
    capped = calc.contract_penalty(ALPHA_VALUE, weeks_late=5, schedule=ALPHA_SCHEDULE, cap_pct=3.0)["result"]
    assert capped["cap_applied"] is True and capped["penalty_pct"] == 3.0 and capped["uncapped_amount"] == 1_200_000.0


def test_penalty_rate_mode_cap_binds_and_does_not():
    under = calc.contract_penalty(ALPHA_VALUE, weeks_late=12, rate_pct_per_week=0.5, cap_pct=10.0)["result"]
    assert under["penalty_amount"] == 1_440_000.0 and under["cap_applied"] is False
    over = calc.contract_penalty(ALPHA_VALUE, weeks_late=12, rate_pct_per_week=1.0, cap_pct=5.0)["result"]
    assert over["cap_applied"] is True and over["penalty_amount"] == 1_200_000.0 and over["uncapped_amount"] == 2_880_000.0


def test_penalty_not_late_is_zero_with_warning():
    for kwargs in ({"weeks_late": 0}, {"days_late": 6}):
        res = calc.contract_penalty(ALPHA_VALUE, schedule=ALPHA_SCHEDULE, **kwargs)
        assert res["result"]["penalty_amount"] == 0.0 and res["warnings"]


def test_penalty_below_first_band_warns():
    sched = [{"min_weeks": 2, "pct": 1.0}]
    res = calc.contract_penalty(ALPHA_VALUE, weeks_late=1, schedule=sched)
    assert res["result"]["penalty_amount"] == 0.0 and any("first band" in w for w in res["warnings"])


def test_penalty_unsorted_schedule_and_decreasing_warning():
    shuffled = list(reversed(ALPHA_SCHEDULE))
    assert calc.contract_penalty(ALPHA_VALUE, weeks_late=3, schedule=shuffled)["result"]["penalty_pct"] == 2.0
    bad = [{"min_weeks": 1, "pct": 2.0}, {"min_weeks": 2, "pct": 1.0}]
    assert calc.contract_penalty(ALPHA_VALUE, weeks_late=2, schedule=bad)["warnings"]


def test_penalty_money_is_exact_not_float_noise():
    assert calc.contract_penalty(24_000_000, weeks_late=1, rate_pct_per_week=0.1)["result"]["penalty_amount"] == 24_000.0
    assert calc.contract_penalty(1234.56, weeks_late=1, rate_pct_per_week=0.5)["result"]["penalty_amount"] == 6.17


def test_penalty_input_validation():
    s = ALPHA_SCHEDULE
    _raises("invalid_input", calc.contract_penalty, 0, weeks_late=1, schedule=s)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, schedule=s)  # no delay
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, days_late=7, schedule=s)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1)  # no terms
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, schedule=s, rate_pct_per_week=1)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1.5, schedule=s)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=-1, schedule=s)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, days_late=-3, schedule=s)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, schedule=[])
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, rate_pct_per_week=-1)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, schedule=s, cap_pct=-1)
    _raises("invalid_input", calc.contract_penalty, ALPHA_VALUE, weeks_late=1, schedule=[{"pct": 1.0}])


# ---- server (stdio) ---------------------------------------------------------

EXPECTED_TOOLS = {"convert_units", "days_between", "explode_requirements", "availability_waterfall", "days_of_cover",
                  "contract_penalty", "supplier_reliability", "evaluate_option", "compare_options", "shift_date"}


async def _session_calls():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.supply_calc.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            good = await s.call_tool("convert_units", {"qty": 2, "from_uom": "MT", "to_uom": "kg"})
            bad = await s.call_tool("availability_waterfall", {"items": [
                {"material_id": "M", "target_uom": "kg", "stock": [{"qty_on_hand": 1}]}]})
            unit = await s.call_tool("convert_units", {"qty": 1, "from_uom": "kg", "to_uom": "m"})
            return tools, json.loads(good.content[0].text), json.loads(bad.content[0].text), json.loads(unit.content[0].text)


def test_server_lists_tools_and_returns_structured_errors():
    tools, good, bad, unit = asyncio.run(_session_calls())
    assert tools == EXPECTED_TOOLS
    assert good["result"]["qty"] == 2000.0
    assert bad["error"]["code"] == "invalid_input"  # malformed row -> error envelope, not a traceback
    assert unit["error"]["code"] == "incompatible_units"


def test_bulk_waterfall_refuses_a_row_of_another_material_or_one_that_does_not_say_whose_it_is():
    stock = [{"qty_on_hand": 100, "qty_quality_hold": 0, "uom": "kg"}]
    po = {"material_id": "OTHER", "qty_ordered": 683.5, "qty_received": 0, "uom": "kg", "promised_date": "2026-11-10"}
    item = {"material_id": "A", "target_uom": "kg", "stock": stock, "inbound": [po]}
    with pytest.raises(calc.CalcError) as exc:
        calc.availability_waterfall_bulk([item], needed_by="2026-12-01")
    assert exc.value.code == "invalid_input" and "inbound[0] belongs to OTHER, not A" in exc.value.message
    ownerless = {**item, "inbound": [{k: v for k, v in po.items() if k != "material_id"}]}
    with pytest.raises(calc.CalcError) as exc:
        calc.availability_waterfall_bulk([ownerless], needed_by="2026-12-01")
    assert "inbound[0] has no material_id" in exc.value.message
    wrong_stock = {**item, "inbound": [], "stock": [{**stock[0], "material_id": "OTHER"}]}
    _raises("invalid_input", calc.availability_waterfall_bulk, [wrong_stock])
    mine = {**item, "inbound": [{**po, "material_id": "A"}]}
    assert calc.availability_waterfall_bulk([mine], needed_by="2026-12-01")["result"]["materials"][0]["inbound_by_needed_by"] == 683.5


def test_supplier_reliability_normalises_the_scale_and_never_turns_no_history_into_zero():
    r = calc.supplier_reliability(on_time=0.71, avg_delay_days=4.8, pos_delivered=7, promised_date="2026-10-30",
                                  last_reviewed="2026-10-05", as_of="2026-10-19")
    assert r["result"]["on_time_percent"] == 71.0 and r["result"]["expected_date"] == "2026-11-04" and r["result"]["review_stale"] is False
    assert any("average delay" in a for a in r["assumptions"]) and any("fraction" in a for a in r["assumptions"])
    pct = calc.supplier_reliability(on_time=95, on_time_unit="%")["result"]
    assert pct["on_time_share"] == 0.95 and calc.supplier_reliability(on_time=95)["result"]["on_time_share"] == 0.95
    blank = calc.supplier_reliability()
    assert blank["result"]["insufficient_history"] is True and "on_time_share" not in blank["result"] and "no delivery history" in blank["warnings"][0]


def test_supplier_reliability_flags_a_stale_review_and_refuses_impossible_input():
    old = calc.supplier_reliability(on_time=0.95, last_reviewed="2026-06-30", as_of="2026-10-19")
    assert old["result"]["review_age_days"] == 111 and old["result"]["review_stale"] is True and "111 days" in old["warnings"][0]
    _raises("invalid_input", calc.supplier_reliability, on_time=140)
    _raises("invalid_input", calc.supplier_reliability, on_time=0.9, on_time_unit="pct")
    _raises("invalid_input", calc.supplier_reliability, avg_delay_days=-1)
    _raises("invalid_input", calc.supplier_reliability, on_time=0.9, avg_delay_days=2, promised_date="soon")


# ---- evaluate_option / compare_options ---------------------------------------------------------------

GAP = dict(gap_qty=95.6, needed_by="2026-11-03", as_of="2026-10-19")


def test_a_substitute_in_stock_is_feasible_now_and_a_condition_is_carried_not_judged():
    plain = calc.evaluate_option("substitute", option_qty=780.1, **GAP)["result"]
    assert plain["feasible"] and plain["closes_gap"] and plain["arrives_on"] == "2026-10-19" and plain["gap_closed"] == 95.6
    cond = calc.evaluate_option("substitute", option_qty=827.6, conditions=["only with the sealing washer fitted"], **GAP)["result"]
    assert cond["feasible"] and cond["conditions"] == ["only with the sealing washer fitted"]


def test_a_reorder_that_arrives_after_the_needed_by_date_is_infeasible_and_the_minimum_order_is_applied():
    res = calc.evaluate_option("reorder", option_qty=95.6, lead_time_days=21, moq=200, unit_cost=2.0, **GAP)
    r = res["result"]
    assert r["feasible"] is False and "6 day(s) after the needed-by date" in r["violations"][0]
    assert r["order_qty"] == 200.0 and r["cost"] == 400.0 and any("minimum order quantity" in a for a in res["assumptions"])
    ok = calc.evaluate_option("reorder", option_qty=95.6, lead_time_days=10, moq=50, **GAP)["result"]
    assert ok["feasible"] and ok["order_qty"] == 95.6 and ok["cost"] is None


def test_an_expedite_is_feasible_before_the_suppliers_deadline_and_reports_the_approval_it_needs():
    kw = dict(gap_qty=156.7, needed_by="2026-11-03", as_of="2026-10-19", option_qty=535.6, arrives_on="2026-11-02", fee=12000, approver="Operations Head")
    live = calc.evaluate_option("expedite", act_by="2026-10-22", **kw)["result"]
    assert live["feasible"] and live["needs_approval"] == "Operations Head" and live["days_left_to_act"] == 3 and live["cost"] == 12000.0
    late = calc.evaluate_option("expedite", act_by="2026-10-18", **kw)["result"]
    assert late["feasible"] is False and "has passed" in late["violations"][0]


def test_an_option_that_only_partly_covers_the_gap_is_feasible_and_says_what_remains():
    part = calc.evaluate_option("substitute", option_qty=40, **GAP)["result"]
    assert part["feasible"] and part["closes_gap"] is False and part["gap_closed"] == 40.0 and part["remaining_gap"] == 55.6


def test_evaluate_option_refuses_bad_input():
    _raises("invalid_input", calc.evaluate_option, "buy_elsewhere", option_qty=1, **GAP)
    _raises("invalid_input", calc.evaluate_option, "reorder", option_qty=1, **GAP)  # no arrival and no lead time
    _raises("invalid_input", calc.evaluate_option, "substitute", option_qty=1, gap_qty=0, needed_by="2026-11-03", as_of="2026-10-19")
    _raises("invalid_input", calc.evaluate_option, "substitute", option_qty=-1, **GAP)


def test_compare_options_ranks_on_stated_criteria_excludes_the_infeasible_and_includes_doing_nothing():
    def opt(label, **kw):
        return {**calc.evaluate_option(**kw)["result"], "label": label}

    clean = opt("substitute A", kind="substitute", option_qty=780.1, **GAP)
    washer = opt("substitute B", kind="substitute", option_qty=827.6, conditions=["needs a washer"], **GAP)
    late = opt("reorder", kind="reorder", option_qty=95.6, lead_time_days=21, **GAP)
    paid = opt("expedite", kind="expedite", option_qty=535.6, arrives_on="2026-11-02", fee=500000, **GAP)
    res = calc.compare_options([washer, clean, late, paid], do_nothing_exposure=300000)
    assert [r["label"] for r in res["result"]["ranking"]] == ["substitute A", "substitute B", "expedite"]  # no cost before a cost, fewer conditions first
    assert res["result"]["excluded"] == [{"label": "reorder", "violations": late["violations"]}]
    assert res["result"]["do_nothing"]["exposure"] == 300000.0 and "expedite" in res["warnings"][0]  # costs more than doing nothing
    none = calc.compare_options([late])
    assert none["result"]["ranking"] == [] and "no option is feasible" in none["warnings"][0]


def test_compare_options_refuses_unlabelled_duplicate_or_malformed_options():
    good = {**calc.evaluate_option("substitute", option_qty=100, **GAP)["result"], "label": "x"}
    _raises("invalid_input", calc.compare_options, [])
    _raises("invalid_input", calc.compare_options, [{k: v for k, v in good.items() if k != "label"}])
    _raises("invalid_input", calc.compare_options, [good, dict(good)])
    _raises("invalid_input", calc.compare_options, [{"label": "y"}])


def test_shift_date_moves_a_date_in_calendar_or_working_days_and_refuses_bad_input():
    assert calc.shift_date("2026-11-04", -7)["result"]["date"] == "2026-10-28"  # a what-if: the PO comes a week early
    assert calc.shift_date("2026-11-04", 14)["result"]["date"] == "2026-11-18"
    assert calc.shift_date("2026-10-30", 1, "working")["result"]["date"] == "2026-11-02"  # Friday to Monday
    assert calc.shift_date("2026-11-02", -1, "working")["result"]["date"] == "2026-10-30"
    assert calc.shift_date("2026-11-04", 0)["result"]["date"] == "2026-11-04"
    _raises("invalid_input", calc.shift_date, "soon", 3)
    _raises("invalid_input", calc.shift_date, "2026-11-04", 1.5)
    _raises("invalid_input", calc.shift_date, "2026-11-04", 3, "lunar")
