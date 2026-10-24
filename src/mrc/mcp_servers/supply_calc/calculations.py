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
    reservations: {qty_reserved, uom, project_id, status?}   only ACTIVE (or no status) count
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
