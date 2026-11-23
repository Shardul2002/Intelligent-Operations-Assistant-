"""supply_calc MCP server (stdio). Deterministic arithmetic over rows the agent already retrieved.

Run:  python -m mrc.mcp_servers.supply_calc.server

No retrieval happens here: pass in rows copied from erp_sql / excel_files results. Bad input
comes back as a structured error, never a traceback.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP

from mrc.mcp_servers.supply_calc import calculations as calc

mcp = FastMCP("supply_calc")
GUIDE = Path(__file__).with_name("guide.md")


@mcp.resource("guide://supply_calc")
def guide() -> str:
    """What this source contains and how it fits together."""
    return GUIDE.read_text(encoding="utf-8")


def _guard(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except calc.CalcError as exc:
        return calc.error_envelope(exc)
    except (KeyError, TypeError) as exc:  # a row missing a field or of the wrong shape
        return calc.error_envelope(calc.CalcError("invalid_input", f"malformed input: {exc!r}"))


@mcp.tool()
def convert_units(qty: float, from_uom: str, to_uom: str) -> dict[str, Any]:
    """Convert a quantity between units (kg/g/MT/lb, m/mm/cm/in/ft, pcs/dozen/box10). Use whenever
    two sources state different units (e.g. ERP kg vs stores sheet MT). Unknown units and
    cross-dimension conversions (kg to m, sheet to pcs) return an error - never guessed."""
    return _guard(lambda: calc.convert_units(qty, from_uom, to_uom))


@mcp.tool()
def days_between(start: str, end: str, calendar: str = "calendar") -> dict[str, Any]:
    """Days from start to end (ISO dates), end counted, start not. calendar='calendar' or
    'working' (Mon-Fri, no holidays). Use for the window to a milestone and for slip in days;
    never count days yourself."""
    return _guard(lambda: calc.days_between(start, end, calendar))


@mcp.tool()
def explode_requirements(bom_lines: list[dict[str, Any]], due_on_or_before: str | None = None) -> dict[str, Any]:
    """Total required quantity per material from BOM lines (as returned by erp_sql.get_bom:
    material_id, qty_required, uom, milestone_due, bom_line_id), phased by milestone date.
    Pass due_on_or_before to count only what is needed by that date. Mixed uoms for one
    material are converted into the first line's uom."""
    return _guard(lambda: calc.explode_requirements(bom_lines, due_on_or_before))


@mcp.tool()
def availability_waterfall(
    items: list[dict[str, Any]],
    needed_by: str | None = None,
    for_project: str | None = None,
) -> dict[str, Any]:
    """Availability of one or MANY materials in a single call: on hand - quality hold - reserved for other
    projects = usable now, plus inbound open PO remainder promised by needed_by. items: one per material,
    {material_id, target_uom, stock: [{qty_on_hand, qty_quality_hold, uom}], reservations: [{material_id,
    qty_reserved, uom, project_id, status}], inbound: [{material_id, qty_ordered, qty_received, uom, promised_date,
    at_risk}]}; reservation and inbound rows must carry their material_id, and a row of another material is refused; at_risk
    is true where supplier evidence says a line will slip. needed_by and for_project apply to every item.
    Set for_project so that project's own reservations are not deducted; each reservation row must then
    carry its project_id or the call is refused. Returns one result per material. De-duplicate and reconcile
    conflicting rows BEFORE calling; this tool trusts what it is given, and one invalid item refuses the call."""
    return _guard(lambda: calc.availability_waterfall_bulk(items, needed_by, for_project))


@mcp.tool()
def shift_date(start: str, days: int, calendar: str = "calendar") -> dict[str, Any]:
    """The date `days` after an ISO date `start` (negative days: before), in calendar days or working days (Monday to Friday, no
    holiday calendar). Use for a hypothetical on a date ('what if the PO comes a week early': shift its promised date by -7)
    instead of counting yourself."""
    return _guard(lambda: calc.shift_date(start, days, calendar))


@mcp.tool()
def evaluate_option(
    kind: str,
    gap_qty: float,
    needed_by: str,
    as_of: str,
    option_qty: float,
    arrives_on: str | None = None,
    lead_time_days: float | None = None,
    act_by: str | None = None,
    moq: float | None = None,
    unit_cost: float | None = None,
    fee: float | None = None,
    approver: str | None = None,
    conditions: list[str] | None = None,
) -> dict[str, Any]:
    """Is one way of closing a shortage feasible, and what would it do? kind: 'expedite' (a PO delivered earlier:
    arrives_on is the pulled-in date, act_by the supplier's deadline, fee the charge), 'substitute' (stock of an approved
    alternative: omit arrives_on, it is on hand; option_qty is its usable stock from availability_waterfall, never a sum you add up), or 'reorder' (lead_time_days, moq, unit_cost). Pass the facts you read, each
    exactly as a result shows it. Returns feasible with the violations (deadline passed, arrives after needed_by), gap closed,
    cost, arrival date, and needs_approval (the role you pass) and conditions. Never recommend an action whose result says
    feasible false."""
    return _guard(lambda: calc.evaluate_option(kind, gap_qty, needed_by, as_of, option_qty, arrives_on, lead_time_days, act_by, moq,
                                               unit_cost, fee, approver, conditions))


@mcp.tool()
def compare_options(options: list[dict[str, Any]], do_nothing_exposure: float | None = None) -> dict[str, Any]:
    """Rank the options you evaluated. options: the `result` objects of evaluate_option, each with a `label` you add. Infeasible
    ones are excluded and listed with why; the rest are ranked by: closes the whole gap, lower cost, earlier arrival, fewer
    conditions and approvals. Pass do_nothing_exposure (for example the contract penalty exposure) to include doing nothing and to
    be warned when an option costs more than that."""
    return _guard(lambda: calc.compare_options(options, do_nothing_exposure))


@mcp.tool()
def supplier_reliability(
    on_time: float | None = None,
    on_time_unit: str | None = None,
    avg_delay_days: float | None = None,
    pos_delivered: float | None = None,
    promised_date: str | None = None,
    last_reviewed: str | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """One supplier's delivery record, normalised, from a scorecard row's own figures. on_time may be a fraction
    (0.92) or a percentage (95); pass on_time_unit '%' when the sheet wrote a percentage. No on_time and no delay
    means no history, reported as such, never as zero. With promised_date it adds an expected date = promised date +
    average delay (history, not a promise); with last_reviewed and as_of it flags a stale review. Use for how
    reliable a supplier is and for a realistic date when no firm statement exists."""
    return _guard(lambda: calc.supplier_reliability(on_time, on_time_unit, avg_delay_days, pos_delivered, promised_date, last_reviewed, as_of))


@mcp.tool()
def contract_penalty(
    contract_value: float,
    weeks_late: int | None = None,
    days_late: int | None = None,
    schedule: list[dict[str, Any]] | None = None,
    rate_pct_per_week: float | None = None,
    cap_pct: float | None = None,
    currency: str | None = None,
) -> dict[str, Any]:
    """Late-delivery damages for a contract, in the contract's currency. Take the terms from the
    GOVERNING clauses (doc_store.get_clauses with governing_only=True), never a superseded one.
    Delay: weeks_late, or days_late (full weeks only; use days_between for the day count). Terms,
    exactly one of: schedule [{min_weeks, pct}] for a cumulative table ('5 or more' = min_weeks 5),
    or rate_pct_per_week. Add cap_pct if the contract has a cap. Do not multiply percentages yourself."""
    return _guard(lambda: calc.contract_penalty(
        contract_value, weeks_late, days_late, schedule, rate_pct_per_week, cap_pct, currency))


@mcp.tool()
def days_of_cover(
    usable_qty: float,
    daily_rate: float | None = None,
    requirement_qty: float | None = None,
    window_days: float | None = None,
    usable_qty_alt: float | None = None,
    daily_rate_alt: float | None = None,
) -> dict[str, Any]:
    """How many days usable stock lasts, as a low-high range, with the consumption basis stated.
    Give daily_rate, OR requirement_qty + window_days (requirement spread evenly - an assumed
    rate, say so in the answer). Add usable_qty_alt / daily_rate_alt to widen the range, e.g.
    when ERP and Excel disagree on stock. All quantities in one uom (convert first)."""
    return _guard(lambda: calc.days_of_cover(
        usable_qty, daily_rate, requirement_qty, window_days, usable_qty_alt, daily_rate_alt))


if __name__ == "__main__":
    mcp.run()
