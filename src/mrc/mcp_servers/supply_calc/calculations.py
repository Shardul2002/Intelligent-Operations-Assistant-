"""Deterministic supply calculations (FR-C1..C5). Pure functions: no I/O, no clock, no LLM.

The agent retrieves Evidence Items through the other servers and passes the rows in here;
every total, conversion and day count in an Answer Card comes from this module
(instructions.md section 1, rule 1).

Success envelope:
    {"source_id", "location", "result", "assumptions", "warnings"}
Failure envelope:
    {"source_id", "error": {"code", "message"}}
Error codes: invalid_input, unknown_unit, incompatible_units.

Conventions (stated in "assumptions" so a card can quote them, CH4):
- Quantities keep their own uom until converted here; an unknown unit raises, never guesses
  (instructions.md section 3). "sheet" is its own dimension: no sheet<->pcs factor is invented.
- Where inputs conflict or are missing, the conservative reading is used and a warning says so
  (project.md D7).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

SOURCE_ID = "supply_calc"
QTY_DECIMALS = 4  # quantity precision in outputs
DAYS_DECIMALS = 2

# uom -> (dimension, factor to that dimension's base unit). Lower-case keys.
_UNITS: dict[str, tuple[str, float]] = {
    "kg": ("mass", 1.0), "g": ("mass", 0.001), "mt": ("mass", 1000.0), "t": ("mass", 1000.0),
    "tonne": ("mass", 1000.0), "lb": ("mass", 0.45359237),
    "m": ("length", 1.0), "mm": ("length", 0.001), "cm": ("length", 0.01),
    "in": ("length", 0.0254), "ft": ("length", 0.3048),
    "pcs": ("count", 1.0), "pc": ("count", 1.0), "ea": ("count", 1.0), "nos": ("count", 1.0),
    "dozen": ("count", 12.0), "box10": ("count", 10.0), "box_of_10": ("count", 10.0),
    "sheet": ("sheet", 1.0),
}


class CalcError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def error_envelope(exc: CalcError) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": exc.code, "message": exc.message}}


def _ok(location: str, result: Any, assumptions: list[str], warnings: list[str]) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "location": location, "result": result,
            "assumptions": assumptions, "warnings": warnings}


def _q(x: float) -> float:
    return round(x, QTY_DECIMALS)


def _unit(uom: str) -> tuple[str, float]:
    key = str(uom).strip().lower()
    if key not in _UNITS:
        raise CalcError("unknown_unit", f"unknown unit '{uom}'; known: {sorted(_UNITS)}")
    return _UNITS[key]


def _convert(qty: float, from_uom: str, to_uom: str) -> float:
    d_from, f_from = _unit(from_uom)
    d_to, f_to = _unit(to_uom)
    if d_from != d_to:
        raise CalcError("incompatible_units", f"cannot convert {from_uom} ({d_from}) to {to_uom} ({d_to})")
    return qty * f_from / f_to


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CalcError("invalid_input", f"{name} must be a number, got {value!r}")
    return float(value)


def _date(value: Any, name: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise CalcError("invalid_input", f"{name} must be an ISO date (YYYY-MM-DD), got {value!r}") from None


# ---- FR-C5 ------------------------------------------------------------------

def shift_date(start: str, days: int, calendar: str = "calendar") -> dict[str, Any]:
    """The date `days` after `start` (negative: before). 'calendar' counts every day; 'working' counts Monday to Friday only, with no
    holiday calendar. For a what-if such as 'a week early': shift the promised date by -7."""
    if calendar not in ("calendar", "working"):
        raise CalcError("invalid_input", f"calendar must be 'calendar' or 'working', got {calendar!r}")
    n = _number(days, "days")
    if n != int(n):
        raise CalcError("invalid_input", f"days must be a whole number, got {n:g}")
    d, step, left = _date(start, "start"), (1 if n >= 0 else -1), int(abs(n))
    if calendar == "calendar":
        d = d + timedelta(days=int(n))
    else:
        while left:
            d += timedelta(days=step)
            if d.weekday() < 5:
                left -= 1
    basis = "calendar days" if calendar == "calendar" else "working days (Monday to Friday, no holiday calendar)"
    return _ok("shift_date", {"start": start, "days": int(n), "calendar": calendar, "date": d.isoformat()},
               [f"shifted by {int(n)} {basis}"], [])


def convert_units(qty: float, from_uom: str, to_uom: str) -> dict[str, Any]:
    result = _convert(_number(qty, "qty"), from_uom, to_uom)
    _, f_from = _unit(from_uom)
    _, f_to = _unit(to_uom)
    return _ok("convert_units", {"qty": _q(result), "uom": to_uom, "factor": f_from / f_to}, [], [])


# ---- dates (CH4: calendar vs working days) ------------------------------------

def days_between(start: str, end: str, calendar: str = "calendar") -> dict[str, Any]:
    """Days elapsed from start to end: the end date counts, the start date does not.
    'working' counts Monday-Friday only; there is no holiday calendar. Negative if end < start."""
    if calendar not in ("calendar", "working"):
        raise CalcError("invalid_input", f"calendar must be 'calendar' or 'working', got {calendar!r}")
    s, e = _date(start, "start"), _date(end, "end")
    sign, lo, hi = (1, s, e) if e >= s else (-1, e, s)
    calendar_days = (hi - lo).days
    if calendar == "calendar":
        days = calendar_days
        basis = "calendar days, end date counted, start date not"
    else:
        days = sum(1 for i in range(1, calendar_days + 1) if (lo + timedelta(days=i)).weekday() < 5)
        basis = "working days (Mon-Fri, no holiday calendar), end date counted, start date not"
    warnings = ["end is before start; result is negative"] if sign < 0 else []
    return _ok("days_between", {"days": sign * days, "calendar": calendar, "start": start, "end": end},
               [basis], warnings)


# ---- FR-C3 ------------------------------------------------------------------

def explode_requirements(bom_lines: list[dict[str, Any]], due_on_or_before: str | None = None) -> dict[str, Any]:
    """Total requirement per material from BOM lines, phased by milestone due date.

    Each line: {material_id, qty_required, uom, milestone_due?, bom_line_id?}. A material's
    total is expressed in the uom of its first line; other lines are converted into it.
    """
    cutoff = _date(due_on_or_before, "due_on_or_before") if due_on_or_before else None
    warnings: list[str] = []
    materials: dict[str, dict[str, Any]] = {}

    for i, line in enumerate(bom_lines):
        mid = line.get("material_id")
        if not mid:
            raise CalcError("invalid_input", f"bom_lines[{i}] has no material_id")
        qty = _number(line.get("qty_required"), f"bom_lines[{i}].qty_required")
        if qty < 0:
            raise CalcError("invalid_input", f"bom_lines[{i}].qty_required is negative")
        due = line.get("milestone_due")
        if due is not None:
            _date(due, f"bom_lines[{i}].milestone_due")
        elif cutoff:
            warnings.append(f"{mid}: BOM line {line.get('bom_line_id', i)} has no milestone date; included (conservative)")

        m = materials.setdefault(mid, {"material_id": mid, "uom": line["uom"], "phases": {}, "excluded": []})
        converted = _convert(qty, line["uom"], m["uom"])
        if cutoff and due is not None and _date(due, "milestone_due") > cutoff:
            m["excluded"].append({"due_date": due, "qty": _q(converted), "bom_line_id": line.get("bom_line_id")})
            continue
        phase = m["phases"].setdefault(due, {"due_date": due, "qty": 0.0, "bom_line_ids": []})
        phase["qty"] += converted
        phase["bom_line_ids"].append(line.get("bom_line_id"))

    rows = []
    for m in materials.values():
        phases = sorted(m["phases"].values(), key=lambda p: (p["due_date"] is None, p["due_date"] or ""))
        for p in phases:
            p["qty"] = _q(p["qty"])
        rows.append({
            "material_id": m["material_id"], "uom": m["uom"],
            "total_required": _q(sum(p["qty"] for p in phases)),
            "phases": phases, "excluded_after_cutoff": m["excluded"],
        })
    rows.sort(key=lambda r: r["material_id"])
    assumptions = ["total per material is in the uom of its first BOM line"]
    if cutoff:
        assumptions.append(f"only lines with milestone due on or before {due_on_or_before}")
    return _ok("explode_requirements", rows, assumptions, warnings)


# ---- FR-C2 ------------------------------------------------------------------

def availability_waterfall(
    stock: list[dict[str, Any]],
    target_uom: str,
    reservations: list[dict[str, Any]] | None = None,
    inbound: list[dict[str, Any]] | None = None,
    needed_by: str | None = None,
    for_project: str | None = None,
) -> dict[str, Any]:
    """on-hand - quality hold - reserved for OTHER projects = usable now; + inbound by date.

    stock:        {qty_on_hand, qty_quality_hold, uom, store_id?}
    reservations: {qty_reserved, uom, project_id, status?}   only ACTIVE (or no status) count; project_id is required
                  when for_project is set
    inbound:      {qty_ordered, qty_received?, uom, promised_date, po_line_id?, at_risk?}
    Callers must de-duplicate rows first (duplicate PO lines, CH11, are a Reconciler job).
    """
    needed = _date(needed_by, "needed_by") if needed_by else None
    warnings: list[str] = []
    assumptions = [
        f"all quantities converted to {target_uom}",
        "usable now = on hand - quality hold - active reservations of other projects",
    ]

    on_hand = hold = 0.0
    for i, row in enumerate(stock):
        q_on, q_hold = _number(row.get("qty_on_hand"), f"stock[{i}].qty_on_hand"), \
            _number(row.get("qty_quality_hold", 0), f"stock[{i}].qty_quality_hold")
        if q_on < 0:
            warnings.append(f"stock[{i}] ({row.get('store_id')}) has negative on-hand {q_on}")
        if q_hold > q_on:
            warnings.append(f"stock[{i}] ({row.get('store_id')}) quality hold {q_hold} exceeds on-hand {q_on}")
        on_hand += _convert(q_on, row["uom"], target_uom)
        hold += _convert(q_hold, row["uom"], target_uom)

    reserved_other = reserved_own = 0.0
    excluded_res = []
    for i, r in enumerate(reservations or []):
        status = r.get("status")
        if status is not None and str(status).upper() != "ACTIVE":
            excluded_res.append({"reservation_id": r.get("reservation_id"), "status": status})
            continue
        if for_project is not None and not r.get("project_id"):
            # without it the row cannot be told from another project's, and would be deducted silently
            raise CalcError("invalid_input", f"reservations[{i}] has no project_id, so it cannot be told apart from another "
                                             f"project's reservation while for_project is set; pass the row as the source returned it")
        qty = _convert(_number(r.get("qty_reserved"), f"reservations[{i}].qty_reserved"), r["uom"], target_uom)
        if for_project is not None and r.get("project_id") == for_project:
            reserved_own += qty
        else:
            reserved_other += qty
    if for_project is not None:
        assumptions.append(f"reservations held by {for_project} are not deducted (stock is allocated to it)")

    usable = on_hand - hold - reserved_other
    if usable < 0:
        warnings.append(f"usable now is negative ({_q(usable)} {target_uom}): reservations exceed free stock")

    counted, at_risk_qty, late, undated = [], 0.0, [], []
    for i, line in enumerate(inbound or []):
        ordered = _number(line.get("qty_ordered"), f"inbound[{i}].qty_ordered")
        received = _number(line.get("qty_received", 0), f"inbound[{i}].qty_received")
        remaining = max(ordered - received, 0.0)
        if received > ordered:
            warnings.append(f"inbound[{i}] ({line.get('po_line_id')}) received {received} exceeds ordered {ordered}")
        remaining = _convert(remaining, line["uom"], target_uom)
        promised = line.get("promised_date")
        tag = {"po_line_id": line.get("po_line_id"), "qty": _q(remaining), "promised_date": promised}
        if not promised:
            undated.append(tag)
            warnings.append(f"inbound[{i}] ({line.get('po_line_id')}) has no promised date; not counted")
        elif needed is not None and _date(promised, f"inbound[{i}].promised_date") > needed:
            late.append(tag)
        else:
            counted.append(tag)
            if line.get("at_risk"):
                at_risk_qty += remaining
    if needed is None and inbound:
        assumptions.append("no needed_by given: every dated open PO line counted as inbound")
    else:
        assumptions.append("inbound counts only the unreceived remainder of open PO lines promised on or before needed_by")

    inbound_total = sum(t["qty"] for t in counted)
    result = {
        "uom": target_uom,
        "waterfall": [
            {"step": "on_hand", "qty": _q(on_hand)},
            {"step": "quality_hold", "qty": _q(-hold)},
            {"step": "reserved_other_projects", "qty": _q(-reserved_other)},
            {"step": "usable_now", "qty": _q(usable)},
            {"step": "inbound_by_needed_by", "qty": _q(inbound_total)},
            {"step": "available_by_needed_by", "qty": _q(usable + inbound_total)},
        ],
        "usable_now": _q(usable),
        "inbound_by_needed_by": _q(inbound_total),
        "inbound_at_risk": _q(at_risk_qty),
        "available_by_needed_by": _q(usable + inbound_total),
        "available_by_needed_by_excl_at_risk_inbound": _q(usable + inbound_total - at_risk_qty),
        "reserved_for_own_project": _q(reserved_own),
        "inbound_lines_counted": counted,
        "inbound_lines_after_needed_by": late,
        "inbound_lines_undated": undated,
        "reservations_excluded": excluded_res,
    }
    return _ok("availability_waterfall", result, assumptions, warnings)


def _check_row_owners(i: int, mid: str, item: dict[str, Any]) -> None:
    """Every reservation and inbound row must carry the material_id it was returned with, and it must be this item's.
    Without it a row of a neighbouring material (another variant's purchase order) is added in silently. A stock row may
    omit it (it can come from a sheet, which names the material elsewhere) but if it has one it must match."""
    for kind, rows, required in (("stock", item.get("stock"), False), ("reservations", item.get("reservations"), True),
                                 ("inbound", item.get("inbound"), True)):
        for j, row in enumerate(rows or []):
            owner = row.get("material_id") if isinstance(row, dict) else None
            if owner is None and required:
                raise CalcError("invalid_input", f"items[{i}] ({mid}): {kind}[{j}] has no material_id, so it cannot be checked "
                                                 f"to belong to {mid}; pass the row as the source returned it")
            if owner is not None and owner != mid:
                raise CalcError("invalid_input", f"items[{i}] ({mid}): {kind}[{j}] belongs to {owner}, not {mid}; "
                                                 f"leave other materials' rows out")


def availability_waterfall_bulk(
    items: list[dict[str, Any]], needed_by: str | None = None, for_project: str | None = None,
) -> dict[str, Any]:
    """availability_waterfall for many materials in one call, so a BOM costs one call, not one per line.

    items: one per material, {material_id, target_uom, stock, reservations?, inbound?} (rows as in availability_waterfall).
    needed_by and for_project apply to every item. Each material is calculated exactly as a single call would be; one
    invalid item refuses the whole call (named by its position and material_id) rather than returning a partial answer.
    Reservation and inbound rows must carry their material_id and it must be the item's (D29): a row of another material
    is refused, not counted.
    """
    if not isinstance(items, list) or not items:
        raise CalcError("invalid_input", "items must be a non-empty list, one entry per material")
    materials: list[dict[str, Any]] = []
    assumptions: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(items):
        mid = item.get("material_id") if isinstance(item, dict) else None
        if not isinstance(mid, str) or not mid:
            raise CalcError("invalid_input", f"items[{i}] needs a material_id")
        if mid in seen:
            raise CalcError("invalid_input", f"items[{i}]: material_id {mid} appears twice; combine its rows into one item")
        seen.add(mid)
        if not item.get("target_uom") or not isinstance(item.get("stock"), list):
            raise CalcError("invalid_input", f"items[{i}] ({mid}) needs target_uom and a stock list (it may be empty)")
        _check_row_owners(i, mid, item)
        try:
            one = availability_waterfall(item["stock"], item["target_uom"], item.get("reservations"), item.get("inbound"),
                                         needed_by, for_project)
        except CalcError as exc:
            raise CalcError(exc.code, f"items[{i}] ({mid}): {exc.message}") from exc
        materials.append({"material_id": mid, **one["result"]})
        assumptions += [a for a in one["assumptions"] if a not in assumptions]
        warnings += [f"{mid}: {w}" for w in one["warnings"]]
    return _ok("availability_waterfall", {"materials": materials}, assumptions, warnings)


# ---- actions: is an option feasible, what does it do, and which is best (FR-A2 to A4; project.md D41) ----------------------

OPTION_KINDS = ("expedite", "substitute", "reorder")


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
    """Whether one way of closing a shortage is feasible, and what it would do. Deterministic: the caller passes the facts it read
    (the dates, the quantity available, the minimum order, the fee, the approving role, any condition) and gets the arithmetic and the
    checks back; nothing is looked up here.

    kind: 'expedite' (a purchase order delivered earlier: arrives_on is the pulled-in date, act_by the supplier's deadline, fee
    the charge), 'substitute' (stock of an approved alternative: arrives_on omitted means on hand now), or 'reorder' (a new
    order: lead_time_days, moq, unit_cost). It is feasible only if the deadline to act has not passed and the supply arrives by
    needed_by. A missing approval is not a violation: it is reported as needs_approval, with the role, for the caller to state.
    """
    if kind not in OPTION_KINDS:
        raise CalcError("invalid_input", f"kind must be one of {list(OPTION_KINDS)}, got {kind!r}")
    gap, qty = _number(gap_qty, "gap_qty"), _number(option_qty, "option_qty")
    if gap <= 0:
        raise CalcError("invalid_input", "gap_qty must be positive: there is no shortage to close")
    if qty < 0:
        raise CalcError("invalid_input", "option_qty must not be negative")
    today, due = _date(as_of, "as_of"), _date(needed_by, "needed_by")
    assumptions: list[str] = []
    violations: list[str] = []

    order_qty = qty
    if moq is not None and kind == "reorder":
        minimum = _number(moq, "moq")
        order_qty = max(qty, minimum)
        if order_qty != qty:
            assumptions.append(f"ordered quantity raised from {_q(qty)} to the minimum order quantity {_q(minimum)}")
    if arrives_on is not None:
        arrives = _date(arrives_on, "arrives_on")
    elif lead_time_days is not None:
        arrives = today + timedelta(days=round(_number(lead_time_days, "lead_time_days")))
        assumptions.append(f"arrival = as of date + lead time of {_q(_number(lead_time_days, 'lead_time_days'))} days")
    elif kind == "substitute":
        arrives = today
        assumptions.append("a substitute is stock on hand: available as of the as-of date")
    else:
        raise CalcError("invalid_input", f"{kind} needs arrives_on or lead_time_days")
    if act_by is not None:
        deadline = _date(act_by, "act_by")
        if deadline < today:
            violations.append(f"the deadline to act ({deadline.isoformat()}) has passed")
    else:
        deadline = None
    if arrives > due:
        violations.append(f"arrives {arrives.isoformat()}, {(arrives - due).days} day(s) after the needed-by date {due.isoformat()}")

    covered = min(order_qty, gap)
    cost = None
    if fee is not None or unit_cost is not None:
        cost = _q((_number(fee, "fee") if fee is not None else 0.0) + (_number(unit_cost, "unit_cost") * order_qty if unit_cost is not None else 0.0))
    result = {
        "kind": kind, "feasible": not violations, "violations": violations, "gap_qty": _q(gap), "order_qty": _q(order_qty),
        "gap_closed": _q(covered), "remaining_gap": _q(gap - covered), "closes_gap": covered >= gap,
        "arrives_on": arrives.isoformat(), "days_before_needed_by": (due - arrives).days, "act_by": deadline.isoformat() if deadline else None,
        "days_left_to_act": (deadline - today).days if deadline else None, "cost": cost,
        "needs_approval": approver, "conditions": list(conditions or []),
    }
    return _ok("evaluate_option", result, assumptions, [])


def compare_options(options: list[dict[str, Any]], do_nothing_exposure: float | None = None) -> dict[str, Any]:
    """Rank evaluated options on explicit criteria. `options` are the `result` objects of evaluate_option, each with a `label` the
    caller adds. Infeasible options are excluded and listed with why; the rest are ordered by (1) closes the whole gap, (2) lower
    cost (a substitute in stock costs nothing; another option with no stated cost ranks after those with one), (3) earlier arrival,
    (4) fewer conditions and approvals. 'Do nothing' is added with its exposure when given."""
    if not isinstance(options, list) or not options:
        raise CalcError("invalid_input", "options must be a non-empty list of evaluate_option results, each with a label")
    seen: set[str] = set()
    for i, o in enumerate(options):
        if not isinstance(o, dict) or not o.get("label") or "feasible" not in o or "arrives_on" not in o:
            raise CalcError("invalid_input", f"options[{i}] must be an evaluate_option result with a label")
        if o["label"] in seen:
            raise CalcError("invalid_input", f"options[{i}]: label {o['label']!r} is used twice")
        seen.add(o["label"])
    feasible = [o for o in options if o["feasible"]]
    def spend(o: dict[str, Any]) -> float:  # stock of a substitute on hand costs nothing; any other option with no stated cost ranks after those with one
        return o["cost"] if o.get("cost") is not None else (0.0 if o.get("kind") == "substitute" else float("inf"))

    ordered = sorted(feasible, key=lambda o: (not o.get("closes_gap"), spend(o), o["arrives_on"],
                                              len(o.get("conditions") or []) + (1 if o.get("needs_approval") else 0), o["label"]))
    ranking = [{"rank": n, "label": o["label"], "kind": o.get("kind"), "closes_gap": o.get("closes_gap"), "gap_closed": o.get("gap_closed"),
                "cost": o.get("cost"), "arrives_on": o["arrives_on"], "conditions": o.get("conditions") or [],
                "needs_approval": o.get("needs_approval")} for n, o in enumerate(ordered, start=1)]
    result: dict[str, Any] = {
        "criteria": ["closes the whole gap", "lower cost", "earlier arrival", "fewer conditions and approvals"],
        "ranking": ranking,
        "excluded": [{"label": o["label"], "violations": o["violations"]} for o in options if not o["feasible"]],
    }
    warnings = []
    if not ranking:
        warnings.append("no option is feasible: say so and escalate rather than recommending one")
    if do_nothing_exposure is not None:
        exposure = _number(do_nothing_exposure, "do_nothing_exposure")
        result["do_nothing"] = {"exposure": _q(exposure), "gap_closed": 0.0}
        dearer = [r["label"] for r in ranking if r["cost"] is not None and r["cost"] > exposure]
        if dearer:
            warnings.append(f"costs more than the exposure of doing nothing ({_q(exposure)}): {', '.join(dearer)}")
    return _ok("compare_options", result, ["ranking criteria are applied in the order listed"], warnings)


# ---- supplier reliability (QF4; project.md D40) ---------------------------------

STALE_REVIEW_DAYS = 90  # a scorecard review older than this is flagged (a flag, not a rule: the agent decides what it means)


def supplier_reliability(
    on_time: float | None = None,
    on_time_unit: str | None = None,
    avg_delay_days: float | None = None,
    pos_delivered: float | None = None,
    promised_date: str | None = None,
    last_reviewed: str | None = None,
    as_of: str | None = None,
    stale_review_after_days: int = STALE_REVIEW_DAYS,
) -> dict[str, Any]:
    """A supplier's delivery record as one normalised result, from a scorecard row's figures.

    on_time is a share written as a fraction (0.92) or a percentage (95, or unit '%'): it is returned as both. No on_time means no
    history, which is reported as such and never as zero. With a promised date, the expected date is that date plus the average
    delay in days: a stated assumption from history, not a promise by the supplier. With last_reviewed and as_of, the age of the
    review is returned and flagged when it exceeds stale_review_after_days.
    """
    assumptions: list[str] = []
    warnings: list[str] = []
    result: dict[str, Any] = {"insufficient_history": on_time is None and avg_delay_days is None}
    if on_time is not None:
        raw = _number(on_time, "on_time")
        if on_time_unit not in (None, "%"):
            raise CalcError("invalid_input", f"on_time_unit must be '%' or omitted, got {on_time_unit!r}")
        if raw < 0 or raw > 100:
            raise CalcError("invalid_input", f"on_time must be between 0 and 100, got {raw:g}")
        if on_time_unit == "%":
            share = raw / 100
        elif raw <= 1:
            share = raw
            assumptions.append(f"on_time {raw:g} read as a fraction (0 to 1); pass the unit '%' if it is a percentage")
        else:
            share = raw / 100
            assumptions.append(f"on_time {raw:g} read as a percentage because it is above 1")
        result["on_time_share"], result["on_time_percent"] = round(share, 4), round(share * 100, 2)
    if avg_delay_days is not None:
        delay = _number(avg_delay_days, "avg_delay_days")
        if delay < 0:
            raise CalcError("invalid_input", "avg_delay_days must not be negative")
        result["avg_delay_days"] = delay
    if pos_delivered is not None:
        result["pos_delivered"] = _number(pos_delivered, "pos_delivered")
    if result["insufficient_history"]:
        warnings.append("no delivery history: nothing is known about this supplier, which is not the same as a perfect or a poor record")
    if promised_date is not None:
        if "avg_delay_days" not in result:
            warnings.append("no average delay, so no expected date was computed")
        else:
            promised = _date(promised_date, "promised_date")
            result["expected_date"] = (promised + timedelta(days=round(result["avg_delay_days"]))).isoformat()
            assumptions.append("expected date = promised date + the supplier's average delay in days (history, not a promise)")
    if last_reviewed is not None and as_of is not None:
        age = (_date(as_of, "as_of") - _date(last_reviewed, "last_reviewed")).days
        result["review_age_days"], result["review_stale"] = age, age > stale_review_after_days
        if age > stale_review_after_days:
            warnings.append(f"the scorecard review is {age} days old (more than {stale_review_after_days})")
    return _ok("supplier_reliability", result, assumptions, warnings)


# ---- contract penalty (QF1 exposure; CH8) --------------------------------------

DAYS_PER_WEEK = 7
MONEY_DECIMALS = 2


def _pct_of(value: float, pct: float) -> float:
    # Decimal on the string form so 0.5% of 24,000,000 is exactly 120000, not 119999.99999999999.
    return float(round(Decimal(str(value)) * Decimal(str(pct)) / 100, MONEY_DECIMALS))


def contract_penalty(
    contract_value: float,
    weeks_late: int | None = None,
    days_late: int | None = None,
    schedule: list[dict[str, Any]] | None = None,
    rate_pct_per_week: float | None = None,
    cap_pct: float | None = None,
    currency: str | None = None,
) -> dict[str, Any]:
    """Late-delivery damages under a contract's GOVERNING terms (read them via doc_store first).

    Delay: weeks_late, or days_late (counted in FULL weeks, 20 days = 2 weeks).
    Terms, exactly one of:
      schedule: [{"min_weeks": 3, "pct": 2.0}, ...] cumulative % of contract value; the row with the
                largest min_weeks <= full weeks applies ("5 or more" -> min_weeks 5)
      rate_pct_per_week: % of contract value per full week
    cap_pct (optional with either) limits the total. All amounts in the contract's currency.
    """
    value = _number(contract_value, "contract_value")
    if value <= 0:
        raise CalcError("invalid_input", "contract_value must be positive")
    if (weeks_late is None) == (days_late is None):
        raise CalcError("invalid_input", "give exactly one of weeks_late or days_late")
    if (schedule is None) == (rate_pct_per_week is None):
        raise CalcError("invalid_input", "give exactly one of schedule or rate_pct_per_week")
    if cap_pct is not None and _number(cap_pct, "cap_pct") < 0:
        raise CalcError("invalid_input", "cap_pct must not be negative")

    warnings: list[str] = []
    if days_late is not None:
        days = _number(days_late, "days_late")
        if days < 0:
            raise CalcError("invalid_input", "days_late must not be negative")
        full_weeks = int(days // DAYS_PER_WEEK)
        if days % DAYS_PER_WEEK:
            warnings.append(f"{int(days % DAYS_PER_WEEK)} extra day(s) beyond {full_weeks} full week(s) not penalised")
    else:
        weeks = _number(weeks_late, "weeks_late")
        if weeks < 0 or weeks != int(weeks):
            raise CalcError("invalid_input", "weeks_late must be a non-negative whole number of full weeks")
        full_weeks = int(weeks)

    assumptions = [f"{full_weeks} full week(s) late"]
    if schedule is not None:
        rows = []
        for i, row in enumerate(schedule):
            rows.append((int(_number(row.get("min_weeks"), f"schedule[{i}].min_weeks")),
                         _number(row.get("pct"), f"schedule[{i}].pct")))
        if not rows:
            raise CalcError("invalid_input", "schedule is empty")
        rows.sort()
        if any(b[1] < a[1] for a, b in zip(rows, rows[1:])):
            warnings.append("schedule percentages decrease with delay; check the table was read correctly")
        applicable = [r for r in rows if r[0] <= full_weeks]
        uncapped = applicable[-1][1] if applicable else 0.0
        if full_weeks and not applicable:
            warnings.append(f"delay of {full_weeks} week(s) is below the schedule's first band ({rows[0][0]}); no penalty")
        assumptions.append(f"schedule row min_weeks={applicable[-1][0]} applies (cumulative % of contract value)"
                           if applicable else "no schedule row applies")
    else:
        rate = _number(rate_pct_per_week, "rate_pct_per_week")
        if rate < 0:
            raise CalcError("invalid_input", "rate_pct_per_week must not be negative")
        uncapped = rate * full_weeks
        assumptions.append(f"{rate:g}% of contract value per full week")

    capped = cap_pct is not None and uncapped > cap_pct
    pct = float(cap_pct) if capped else uncapped
    if cap_pct is not None:
        assumptions.append(f"capped at {cap_pct:g}% of contract value")
    if full_weeks == 0:
        warnings.append("not late by a full week: no penalty accrues")

    result = {
        "full_weeks_late": full_weeks, "penalty_pct": pct, "uncapped_pct": uncapped, "cap_applied": capped,
        "penalty_amount": _pct_of(value, pct), "uncapped_amount": _pct_of(value, uncapped),
        "cap_amount": _pct_of(value, cap_pct) if cap_pct is not None else None,
        "contract_value": value, "currency": currency,
    }
    return _ok("contract_penalty", result, assumptions, warnings)


# ---- FR-C4 ------------------------------------------------------------------

def days_of_cover(
    usable_qty: float,
    daily_rate: float | None = None,
    requirement_qty: float | None = None,
    window_days: float | None = None,
    usable_qty_alt: float | None = None,
    daily_rate_alt: float | None = None,
) -> dict[str, Any]:
    """Days the usable stock lasts under a stated consumption basis, as a range.

    Basis is either daily_rate, or requirement_qty spread evenly over window_days (an
    ASSUMED rate, not historical draw). The *_alt values widen the range (e.g. ERP vs
    Excel stock, or a faster/slower rate). All quantities must share one uom - convert first.
    """
    rate_from_window = requirement_qty is not None or window_days is not None
    if daily_rate is not None and rate_from_window:
        raise CalcError("invalid_input", "give either daily_rate or requirement_qty+window_days, not both")
    warnings: list[str] = []
    if daily_rate is not None:
        rate = _number(daily_rate, "daily_rate")
        basis = f"daily rate {rate:g}/day as given"
    elif requirement_qty is not None and window_days is not None:
        req, win = _number(requirement_qty, "requirement_qty"), _number(window_days, "window_days")
        if win <= 0:
            raise CalcError("invalid_input", "window_days must be positive")
        rate = req / win
        basis = (f"requirement {req:g} spread evenly over {win:g} days = {rate:.4f}/day "
                 "(assumed rate, not historical consumption)")
    else:
        raise CalcError("invalid_input", "need daily_rate, or both requirement_qty and window_days")
    if rate < 0:
        raise CalcError("invalid_input", "consumption rate is negative")

    stocks = [_number(usable_qty, "usable_qty")]
    if usable_qty_alt is not None:
        stocks.append(_number(usable_qty_alt, "usable_qty_alt"))
    rates = [rate]
    if daily_rate_alt is not None:
        rates.append(_number(daily_rate_alt, "daily_rate_alt"))
        basis += f"; alternate rate {rates[1]:g}/day"
    if any(r < 0 for r in rates):
        raise CalcError("invalid_input", "consumption rate is negative")
    if any(s < 0 for s in stocks):
        warnings.append("a usable quantity is negative; its cover is counted as 0 days")

    if all(r == 0 for r in rates):
        return _ok("days_of_cover", {"days_low": None, "days_high": None, "unbounded": True, "basis": basis},
                   [basis], ["zero consumption: cover is unbounded, not a number of days"])

    days = [max(s, 0.0) / r for s in stocks for r in rates if r > 0]
    if any(r == 0 for r in rates):
        warnings.append("an alternate rate of zero was ignored (unbounded cover); range uses the non-zero rate")
    result = {
        "days_low": round(min(days), DAYS_DECIMALS), "days_high": round(max(days), DAYS_DECIMALS),
        "unbounded": False, "daily_rate": round(rate, 4), "basis": basis,
    }
    return _ok("days_of_cover", result, [basis], warnings)
