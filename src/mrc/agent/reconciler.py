"""Evidence -> one consistent set of facts, with every conflict listed (FR-R1..R4). Rules, not an LLM.

Rules (requirements.md 9.5, kept deliberately small):
- on-hand stock: if ERP and the stores sheet disagree, use the LOWER figure (conservative) and keep both as a range;
  quality hold: the HIGHER figure. The conflict is recorded with the rule applied.
- open PO lines: two lines on the same PO for the same material and promised date are a possible duplicate - the
  later one is left out of inbound (conservative) and the conflict is listed.
- contract terms: doc_store already marks each clause governing / superseded; only governing terms are used.
- stale or unit-less data does not change a value, it becomes a caveat (and lowers confidence downstream).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mrc.agent.config import AgentConfig
from mrc.agent.models import Conflict, EvidenceItem, Understanding

QTY_ROUND = 4


@dataclass
class Reconciled:
    as_of: str
    projects: dict[str, dict[str, Any]] = field(default_factory=dict)
    dispatch_dates: dict[str, str] = field(default_factory=dict)  # project_id -> ERP dispatch milestone
    materials: dict[str, str] = field(default_factory=dict)  # material_id -> name (find_material candidates)
    bom: list[dict[str, Any]] = field(default_factory=list)
    stock: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    reservations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    inbound: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    contract: dict[str, dict[str, Any]] = field(default_factory=dict)  # governing terms by attribute
    contract_versions: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)  # data-quality problems: they lower confidence
    notes: list[str] = field(default_factory=list)  # informational (e.g. an amendment applies): they do not
    sources_seen: set[str] = field(default_factory=set)
    evidence: dict[str, EvidenceItem] = field(default_factory=dict)


def _days_before(as_of: str, other: str | None) -> int | None:
    try:
        return (date.fromisoformat(as_of) - date.fromisoformat(str(other)[:10])).days
    except (TypeError, ValueError):
        return None


def reconcile(evidence: list[EvidenceItem], as_of: str, cfg: AgentConfig) -> Reconciled:
    rec = Reconciled(as_of=as_of)
    rec.evidence = {e.id: e for e in evidence}
    rec.sources_seen = {e.source_system for e in evidence}
    tol = cfg.tolerance.quantity
    by_attr: dict[str, list[EvidenceItem]] = {}
    for e in evidence:
        by_attr.setdefault(e.attribute, []).append(e)

    # --- simple master data -----------------------------------------------------------------
    for e in by_attr.get("project", []):
        rec.projects.setdefault(e.entity["project_id"], {}).update(
            {"name": e.value, **{k: v for k, v in e.detail.items() if v is not None}})
    for e in by_attr.get("dispatch_date", []):
        rec.dispatch_dates[e.entity["project_id"]] = e.value
    for e in by_attr.get("material", []):
        rec.materials[e.entity["material_id"]] = e.value
    seen_lines = set()
    for e in by_attr.get("bom_requirement", []):
        key = e.detail["bom_line_id"]
        if key not in seen_lines:
            seen_lines.add(key)
            rec.bom.append({"project_id": e.entity["project_id"], "material_id": e.entity["material_id"],
                            "bom_line_id": key, "qty_required": e.value, "uom": e.unit,
                            "milestone_due": e.detail.get("milestone_due"), "evidence_id": e.id})

    # --- stock: ERP vs stores sheets -----------------------------------------------------------------
    cells: dict[tuple[str, str], dict[str, dict[str, EvidenceItem]]] = {}  # (material, store) -> attr -> source -> item
    for attr in ("on_hand_qty", "quality_hold_qty"):
        for e in by_attr.get(attr, []):
            key = (e.entity["material_id"], e.entity.get("store_id"))
            cells.setdefault(key, {}).setdefault(attr, {}).setdefault(e.source_system, e)
    unitless: set[str] = set()
    old_counts: dict[str, list[tuple[int, str, str, str]]] = {}
    for (mid, store), attrs in sorted(cells.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        on = attrs.get("on_hand_qty", {})
        if not on:
            continue
        hold = attrs.get("quality_hold_qty", {})
        unit = next((x.unit for x in list(on.values()) + list(hold.values()) if x.unit), None)
        for src, x in list(on.items()) + list(hold.items()):
            if x.unit is None and src == "excel_files":
                unitless.add(str(store))
        on_vals, hold_vals = [x.value for x in on.values()], [x.value for x in hold.values()] or [0.0]
        row = {"store_id": store, "uom": unit, "on_hand_used": min(on_vals), "on_hand_high": max(on_vals),
               "hold_used": max(hold_vals), "hold_low": min(hold_vals),
               "evidence_ids": [x.id for x in list(on.values()) + list(hold.values())]}
        rec.stock.setdefault(mid, []).append(row)
        for name, group, used, rule in (
            ("on_hand_qty", on, row["on_hand_used"], "conservative: the lower on-hand is used until a signed count says otherwise"),
            ("quality_hold_qty", hold, row["hold_used"], "conservative: the higher quality-hold quantity is treated as unavailable"),
        ):
            vals = [x.value for x in group.values()]
            if len(vals) > 1 and max(vals) - min(vals) > tol:
                rec.conflicts.append(Conflict(
                    attribute=name, entity={"material_id": mid, "store_id": store},
                    values=[{"source": s, "value": x.value, "evidence_id": x.id} for s, x in group.items()],
                    rule_applied=rule, value_used=round(used, QTY_ROUND), range=[min(vals), max(vals)]))
        # staleness (a caveat, never a changed value)
        erp = on.get("erp_sql")
        if erp is not None and (d := _days_before(as_of, erp.as_of)) is not None and d > cfg.stale_record_after_days:
            rec.caveats.append(f"Stale record: ERP stock for {mid} in {store} was last updated {erp.as_of} ({d} days before {as_of}).")
        for s, x in on.items():
            counted = x.detail.get("last_counted") or x.detail.get("last_physical_count_date")
            if (d := _days_before(as_of, counted)) is not None and d > cfg.stale_count_after_days:
                old_counts.setdefault(s, []).append((d, mid, store, counted))
    for s, rows in sorted(old_counts.items()):  # one line per source, oldest first (a line per row would swamp the card)
        rows.sort(reverse=True)
        oldest = "; ".join(f"{m} in {st} counted {c} ({d} days)" for d, m, st, c in rows[:3])
        rec.caveats.append(f"Old counts: {len(rows)} {s} stock row(s) were last counted more than "
                           f"{cfg.stale_count_after_days} days before {as_of}. Oldest: {oldest}.")
    if unitless:
        rec.caveats.append(f"The stores sheets for {', '.join(sorted(unitless))} state no unit; assumed to match the ERP's.")

    # --- reservations -----------------------------------------------------------------------------------
    seen_res = set()
    for e in by_attr.get("reserved_qty", []):
        rid = e.detail["reservation_id"]
        if rid in seen_res:
            continue
        seen_res.add(rid)
        rec.reservations.setdefault(e.entity["material_id"], []).append(
            {"reservation_id": rid, "project_id": e.entity["project_id"], "qty_reserved": e.value, "uom": e.unit,
             "status": e.detail["status"], "evidence_id": e.id})

    # --- inbound: open PO lines, possible duplicates left out -------------------------------------------------
    lines: dict[str, dict[str, Any]] = {}
    for e in by_attr.get("open_po_qty", []):
        lines.setdefault(e.entity["po_line_id"], {
            "po_line_id": e.entity["po_line_id"], "po_id": e.entity["po_id"], "material_id": e.entity["material_id"],
            "qty_ordered": e.value, "qty_received": e.detail["qty_received"], "uom": e.unit,
            "promised_date": e.detail["promised_date"], "evidence_id": e.id, "duplicate_of": None})
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for line in lines.values():
        groups.setdefault((line["po_id"], line["material_id"], line["promised_date"]), []).append(line)
    for group in groups.values():
        group.sort(key=lambda ln: ln["po_line_id"])
        keep = group[0]
        for dup in group[1:]:
            dup["duplicate_of"] = keep["po_line_id"]
            kept_rem = max(keep["qty_ordered"] - keep["qty_received"], 0)
            dup_rem = max(dup["qty_ordered"] - dup["qty_received"], 0)
            rec.conflicts.append(Conflict(
                attribute="open_po_line", entity={"material_id": keep["material_id"], "po_id": keep["po_id"]},
                values=[{"source": "erp_sql", "value": ln["qty_ordered"], "evidence_id": ln["evidence_id"],
                         "po_line_id": ln["po_line_id"]} for ln in (keep, dup)],
                rule_applied="possible duplicate (same PO, material and promised date): the later line is left out of inbound",
                value_used=round(kept_rem, QTY_ROUND), range=[round(kept_rem, QTY_ROUND), round(kept_rem + dup_rem, QTY_ROUND)]))
    for line in lines.values():
        rec.inbound.setdefault(line["material_id"], []).append(line)

    # --- contract terms: governing only (doc_store has already decided which clause governs) -------------------
    for attr in ("contract_dispatch_date", "contract_value", "penalty_schedule", "penalty_rate_pct_per_week",
                 "penalty_cap_pct"):
        for e in by_attr.get(attr, []):
            if e.detail.get("status") == "governing":
                rec.contract[attr] = {"value": e.value, "unit": e.unit, "evidence_id": e.id,
                                      "version": e.entity["version"], "clause": e.entity["clause"]}
    for e in by_attr.get("contract_version", []):
        rec.contract_versions.append({"version": e.entity["version"], "document": e.value,
                                      "effective_date": e.as_of, "status": e.detail["status"],
                                      "supersedes_clauses": e.detail["supersedes_clauses"]})
    for v in rec.contract_versions:
        if v["supersedes_clauses"]:
            rec.notes.append(f"{v['document']} (v{v['version']}, effective {v['effective_date']}) supersedes "
                             f"clause(s) {', '.join(v['supersedes_clauses'])} of the original; only governing terms were used.")
    rec.caveats = list(dict.fromkeys(rec.caveats))
    rec.notes = list(dict.fromkeys(rec.notes))
    return rec


# ---- what the calculator will need, and whether we have it -------------------------------------------------

def target_materials(u: Understanding, rec: Reconciled) -> list[str]:
    """Runway: the find_material candidates that Type-X projects actually use (CH1: names are ambiguous, BOMs are not)."""
    type_projects = {pid for pid, p in rec.projects.items() if p.get("project_type") == u.project_type}
    used = {b["material_id"] for b in rec.bom if b["project_id"] in type_projects}
    return sorted(m for m in rec.materials if m in used)


def _stock_gaps(rec: Reconciled, mats: list[str], required: list[str]) -> list[str]:
    """Every material needs stock rows from EACH required stock source, so the cross-check is real. A source with no
    evidence at all is reported separately ('no evidence from ...')."""
    gaps = []
    for src in ("erp_sql", "excel_files"):
        if src not in required or src not in rec.sources_seen:
            continue
        lacking = [m for m in mats if not any(rec.evidence[i].source_system == src
                                              for r in rec.stock.get(m, []) for i in r["evidence_ids"])]
        if lacking:
            gaps.append(f"{src} stock rows for {', '.join(lacking[:6])}")
    return gaps


def missing(u: Understanding, rec: Reconciled, cfg: AgentConfig) -> list[str]:
    """What the next stage needs but does not have. Non-empty -> replan (bounded) or a lower-confidence answer."""
    required = cfg.required_sources.get(u.intent, [])
    gaps = [f"no evidence from {s}" for s in required if s not in rec.sources_seen]
    if u.intent == "dispatch_readiness":
        bom = [b for b in rec.bom if b["project_id"] == u.project_id]
        if not bom:
            return gaps + [f"BOM lines for {u.project_id}"]
        gaps += _stock_gaps(rec, sorted({b["material_id"] for b in bom}), required)
    elif u.intent == "runway":
        if not any(p.get("project_type") == u.project_type for p in rec.projects.values()):
            return gaps + [f"projects of type {u.project_type}"]
        mats = target_materials(u, rec)
        if not mats:
            return gaps + [f"BOM lines linking '{u.material}' to Type {u.project_type} projects (material candidates: "
                           f"{', '.join(sorted(rec.materials)) or 'none yet'})"]
        gaps += _stock_gaps(rec, mats, required)
    elif u.intent == "penalty_exposure":
        if "contract_value" not in rec.contract:
            gaps.append(f"governing contract value for {u.contract_id}")
        if "penalty_schedule" not in rec.contract and "penalty_rate_pct_per_week" not in rec.contract:
            gaps.append(f"governing late-delivery terms for {u.contract_id}")
    return gaps
