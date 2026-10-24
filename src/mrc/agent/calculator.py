"""Reconciled facts -> verdict and numbers, by code, through supply_calc (FR-C1). One recipe per intent.

The verdict, every number and the confidence inputs are decided here; the Composer only words them. Each
supply_calc call is traced as a tool_call and kept as a CalcResult (exact args and result), so any number in
the card can be reproduced.
"""

from __future__ import annotations

import json
import time
from typing import Any

from mrc.agent.models import CalcResult, Computation, KeyNumber, Understanding
from mrc.agent.reconciler import Reconciled, target_materials
from mrc.mcp_servers.supply_calc import calculations as calc
from mrc.tracing.tracer import Tracer

SHOWN_MATERIALS = 3  # tightest materials listed in the card's key numbers


def _fmt(value: float, unit: str | None = None, decimals: int = 1) -> str:
    text = f"{value:,.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{value:,.0f}"
    return f"{text} {unit}" if unit else text


class _Calls:
    """Makes traced supply_calc calls and remembers them."""

    def __init__(self, tracer: Tracer) -> None:
        self.tracer, self.results = tracer, []

    def call(self, tool: str, evidence_ids: list[str] | None = None, **kwargs: Any) -> CalcResult:
        started = time.perf_counter()
        try:
            envelope = getattr(calc, tool)(**kwargs)
        except calc.CalcError as exc:
            envelope = calc.error_envelope(exc)
        self.tracer.tool_call(server="supply_calc", tool=tool, args=kwargs, result=json.dumps(envelope),
                              latency_s=time.perf_counter() - started)
        error = envelope.get("error")
        result = CalcResult(
            id=f"calc_{len(self.results) + 1}", tool=tool, args=kwargs, result=envelope.get("result"),
            assumptions=envelope.get("assumptions", []),
            warnings=envelope.get("warnings", []) + ([error["message"]] if error else []),
            evidence_ids=evidence_ids or [])
        self.results.append(result)
        return result


def _stock_rows(rec: Reconciled, material: str, optimistic: bool) -> list[dict[str, Any]]:
    return [{"store_id": s["store_id"], "uom": s["uom"],
             "qty_on_hand": s["on_hand_high"] if optimistic else s["on_hand_used"],
             "qty_quality_hold": s["hold_low"] if optimistic else s["hold_used"]} for s in rec.stock.get(material, [])]


def _inbound_rows(rec: Reconciled, material: str, optimistic: bool) -> list[dict[str, Any]]:
    return [{"po_line_id": ln["po_line_id"], "qty_ordered": ln["qty_ordered"], "qty_received": ln["qty_received"],
             "uom": ln["uom"], "promised_date": ln["promised_date"]}
            for ln in rec.inbound.get(material, []) if optimistic or not ln["duplicate_of"]]


def _reservation_rows(rec: Reconciled, material: str) -> list[dict[str, Any]]:
    return [{"reservation_id": r["reservation_id"], "qty_reserved": r["qty_reserved"], "uom": r["uom"],
             "project_id": r["project_id"], "status": r["status"]} for r in rec.reservations.get(material, [])]


def _material_ids(rec: Reconciled, material: str) -> list[str]:
    ids = [i for s in rec.stock.get(material, []) for i in s["evidence_ids"]]
    ids += [r["evidence_id"] for r in rec.reservations.get(material, [])]
    ids += [ln["evidence_id"] for ln in rec.inbound.get(material, [])]
    return ids


def _waterfall(calls: _Calls, rec: Reconciled, material: str, uom: str, needed_by: str, project_id: str | None,
               optimistic: bool = False) -> CalcResult:
    return calls.call(
        "availability_waterfall", _material_ids(rec, material), stock=_stock_rows(rec, material, optimistic),
        target_uom=uom, reservations=_reservation_rows(rec, material), inbound=_inbound_rows(rec, material, optimistic),
        needed_by=needed_by, for_project=project_id)


# ---- recipes ---------------------------------------------------------------------------------------------

def dispatch_readiness(tracer: Tracer, u: Understanding, rec: Reconciled) -> Computation:
    calls = _Calls(tracer)
    bom = [b for b in rec.bom if b["project_id"] == u.project_id]
    due = rec.dispatch_dates.get(u.project_id) or max((b["milestone_due"] for b in bom if b["milestone_due"]), default=None)
    if not bom or due is None:
        return Computation(verdict="CANNOT DETERMINE", key_numbers=[], calc_results=[], complete=False,
                           notes=["No BOM lines or dispatch date were found for the project."])
    explode = calls.call("explode_requirements", [b["evidence_id"] for b in bom],
                         bom_lines=[{"bom_line_id": b["bom_line_id"], "material_id": b["material_id"],
                                     "qty_required": b["qty_required"], "uom": b["uom"],
                                     "milestone_due": b["milestone_due"]} for b in bom])
    rows = []  # per material: required, usable, inbound, available, gap (conservative) and optimistic gap
    complete, notes = explode.result is not None, []
    for need in (explode.result or []):
        m = need["material_id"]
        wf = _waterfall(calls, rec, m, need["uom"], due, u.project_id)
        if wf.result is None:
            complete = False
            notes.append(f"Availability for {m} could not be calculated: {'; '.join(wf.warnings)}")
            continue
        r = wf.result
        gap = max(need["total_required"] - r["available_by_needed_by"], 0.0)
        has_range = any(c.entity.get("material_id") == m for c in rec.conflicts)  # a source conflict -> also compute the best case
        gap_best = gap
        if has_range:
            best = _waterfall(calls, rec, m, need["uom"], due, u.project_id, optimistic=True)
            if best.result is not None:
                gap_best = max(need["total_required"] - best.result["available_by_needed_by"], 0.0)
        rows.append({"material": m, "uom": need["uom"], "required": need["total_required"], "usable": r["usable_now"],
                     "inbound": r["inbound_by_needed_by"], "available": r["available_by_needed_by"],
                     "gap": round(gap, 4), "gap_best": round(gap_best, 4), "calc": wf.id,
                     "ev": [b["evidence_id"] for b in bom if b["material_id"] == m]})
    short = [r for r in rows if r["gap"] > 0]
    if not rows:
        verdict = "CANNOT DETERMINE"
    elif not short:
        verdict = "YES"
    elif all(r["gap_best"] > 0 for r in short):
        verdict = "NO"
    else:
        verdict = "AT RISK"  # a shortfall only under the conservative reading of a source conflict
    tightest = sorted(rows, key=lambda r: (r["available"] - r["required"]) / max(r["required"], 1e-9))[:SHOWN_MATERIALS]
    numbers = [KeyNumber(label="Dispatch milestone", value=due, text=due, refs=[explode.id]),
               KeyNumber(label="Materials checked", value=float(len(rows)), text=str(len(rows)), refs=[explode.id]),
               KeyNumber(label="Materials with a shortfall", value=float(len(short)), text=str(len(short)),
                         refs=[r["calc"] for r in short])]
    for r in tightest:
        for label, key in (("required", "required"), ("usable now", "usable"), ("inbound by milestone", "inbound"),
                           ("shortfall", "gap")):
            numbers.append(KeyNumber(label=f"{r['material']} {label}", value=r[key], unit=r["uom"],
                                     text=_fmt(r[key], r["uom"]), refs=[r["calc"]] + r["ev"]))
    return Computation(verdict=verdict, key_numbers=numbers, calc_results=calls.results, notes=notes, complete=complete,
                       facts={"materials_checked": len(rows), "shortfalls": len(short), "dispatch_date": due})


def runway(tracer: Tracer, u: Understanding, rec: Reconciled) -> Computation:
    calls = _Calls(tracer)
    mats = target_materials(u, rec)
    type_projects = {pid for pid, p in rec.projects.items() if p.get("project_type") == u.project_type}
    if not mats:
        return Computation(verdict="CANNOT DETERMINE", key_numbers=[], calc_results=[], complete=False,
                           notes=[f"No Type {u.project_type} project's BOM uses a material matching '{u.material}'."])
    numbers, verdicts, complete, notes = [], [], True, []
    for m in mats:
        bom = [b for b in rec.bom if b["material_id"] == m and b["project_id"] in type_projects]
        due = max((b["milestone_due"] for b in bom if b["milestone_due"]), default=None)
        if due is None:
            complete = False
            notes.append(f"{m} has no milestone date in the Type {u.project_type} BOMs.")
            continue
        explode = calls.call("explode_requirements", [b["evidence_id"] for b in bom], bom_lines=[
            {"bom_line_id": b["bom_line_id"], "material_id": m, "qty_required": b["qty_required"], "uom": b["uom"],
             "milestone_due": b["milestone_due"]} for b in bom])
        need = explode.result[0]
        wf = _waterfall(calls, rec, m, need["uom"], due, None)
        window = calls.call("days_between", start=rec.as_of, end=due)
        if wf.result is None or window.result is None:
            complete = False
            notes.append(f"Runway for {m} could not be calculated.")
            continue
        wf_best = _waterfall(calls, rec, m, need["uom"], due, None, optimistic=True)
        low, high = wf.result["usable_now"], (wf_best.result or wf.result)["usable_now"]
        cover = calls.call("days_of_cover", [], usable_qty=low, requirement_qty=need["total_required"],
                           window_days=window.result["days"], usable_qty_alt=high if high != low else None)
        available = wf.result["available_by_needed_by"]
        best_available = (wf_best.result or wf.result)["available_by_needed_by"]
        verdicts.append("YES" if available >= need["total_required"] else
                        "AT RISK" if best_available >= need["total_required"] else "NO")
        name, uom = rec.materials.get(m, ""), need["uom"]
        refs = [explode.id, wf.id] + [b["evidence_id"] for b in bom]
        numbers += [KeyNumber(label=f"{m} {name} required by {due}", value=need["total_required"], unit=uom,
                              text=_fmt(need["total_required"], uom), refs=refs),
                    KeyNumber(label=f"{m} usable now (lower)", value=low, unit=uom, text=_fmt(low, uom), refs=[wf.id]),
                    KeyNumber(label=f"{m} usable now (higher)", value=high, unit=uom, text=_fmt(high, uom),
                              refs=[wf_best.id]),
                    KeyNumber(label=f"{m} inbound by {due}", value=wf.result["inbound_by_needed_by"], unit=uom,
                              text=_fmt(wf.result["inbound_by_needed_by"], uom), refs=[wf.id]),
                    KeyNumber(label="Days to the milestone", value=float(window.result["days"]), text=str(window.result["days"]),
                              refs=[window.id])]
        if cover.result and not cover.result["unbounded"]:
            numbers += [KeyNumber(label=f"{m} days of cover (low)", value=cover.result["days_low"], text=_fmt(cover.result["days_low"], "days"),
                                  refs=[cover.id]),
                        KeyNumber(label=f"{m} days of cover (high)", value=cover.result["days_high"], text=_fmt(cover.result["days_high"], "days"),
                                  refs=[cover.id]),
                        KeyNumber(label=f"{m} assumed daily draw", value=cover.result["daily_rate"], unit=f"{uom}/day",
                                  text=_fmt(cover.result["daily_rate"], f"{uom}/day", 2), refs=[cover.id])]
            notes.append(f"Days of cover assume {m}'s requirement is used evenly until the milestone; "
                         "this is an assumed rate, not historical consumption.")
    order = {"NO": 0, "AT RISK": 1, "YES": 2}
    verdict = min(verdicts, key=order.__getitem__) if verdicts else "CANNOT DETERMINE"
    return Computation(verdict=verdict, key_numbers=numbers, calc_results=calls.results, notes=notes, complete=complete,
                       facts={"materials": len(mats)})


def penalty_exposure(tracer: Tracer, u: Understanding, rec: Reconciled) -> Computation:
    calls = _Calls(tracer)
    t = rec.contract
    value = t.get("contract_value")
    if value is None or ("penalty_schedule" not in t and "penalty_rate_pct_per_week" not in t) or u.weeks_late is None:
        return Computation(verdict="CANNOT DETERMINE", key_numbers=[], calc_results=[], complete=False,
                           notes=["The governing contract value or late-delivery terms were not found."])
    terms: dict[str, Any] = ({"schedule": t["penalty_schedule"]["value"]} if "penalty_schedule" in t
                             else {"rate_pct_per_week": t["penalty_rate_pct_per_week"]["value"]})
    if "penalty_cap_pct" in t:
        terms["cap_pct"] = t["penalty_cap_pct"]["value"]
    ev = [x["evidence_id"] for x in t.values()]
    res = calls.call("contract_penalty", ev, contract_value=value["value"], weeks_late=u.weeks_late,
                     currency=value["unit"], **terms)
    if res.result is None:
        return Computation(verdict="CANNOT DETERMINE", key_numbers=[], calc_results=calls.results, complete=False,
                           notes=[f"The penalty could not be calculated: {'; '.join(res.warnings)}"])
    r, cur = res.result, value["unit"]
    numbers = [KeyNumber(label="Penalty", value=r["penalty_amount"], unit=cur, text=_fmt(r["penalty_amount"], cur, 0), refs=[res.id]),
               KeyNumber(label="Penalty rate", value=r["penalty_pct"], unit="%", text=_fmt(r["penalty_pct"], "%"), refs=[res.id]),
               KeyNumber(label="Weeks late", value=float(u.weeks_late), text=str(u.weeks_late), refs=[res.id]),
               KeyNumber(label="Contract value", value=value["value"], unit=cur, text=_fmt(value["value"], cur, 0),
                         refs=[value["evidence_id"]])]
    if r["cap_amount"] is not None:
        numbers += [KeyNumber(label="Cap", value=t["penalty_cap_pct"]["value"], unit="%",
                              text=_fmt(t["penalty_cap_pct"]["value"], "%"), refs=[t["penalty_cap_pct"]["evidence_id"]]),
                    KeyNumber(label="Cap amount", value=r["cap_amount"], unit=cur, text=_fmt(r["cap_amount"], cur, 0), refs=[res.id])]
    if "contract_dispatch_date" in t:
        d = t["contract_dispatch_date"]
        numbers.append(KeyNumber(label="Contract dispatch date", value=d["value"], text=d["value"], refs=[d["evidence_id"]]))
    return Computation(verdict="N/A", key_numbers=numbers, calc_results=calls.results, notes=list(res.warnings),
                       facts={"weeks_late": u.weeks_late}, complete=True, must_state=numbers[0].text)


RECIPES = {"dispatch_readiness": dispatch_readiness, "runway": runway, "penalty_exposure": penalty_exposure}


def run(tracer: Tracer, u: Understanding, rec: Reconciled) -> Computation:
    return RECIPES[u.intent](tracer, u, rec)
