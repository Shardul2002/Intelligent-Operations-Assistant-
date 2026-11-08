"""Data-quality signals found in the evidence, by code. Detection only - this module never picks a value.

Which source to trust, what to do with a stale record, how to settle a disagreement: all of that is company policy
in rulebook.md, applied by the agent. Code only notices the things the rulebook says must be disclosed, so a guardrail
can check the answer discloses them (the agent cannot quietly skip a conflict it was shown).

Signals:
- source_disagreement: two sources report different numbers for the same fact (same attribute, same entity).
- possible_duplicate:  open PO lines on the same order, item and promised date.
- stale_record:        a system record not updated within `stale_record_after_days` of as_of (one signal per source).
- old_count:           a physical count older than `stale_count_after_days` (one signal per source).
- unit_missing:        quantities that state no unit (one signal per source).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from mrc.agent.config import AgentConfig
from mrc.agent.models import EvidenceItem, Signal

SYSTEM_RECORD_ATTRIBUTES = ("on_hand_qty", "quality_hold_qty", "reserved_qty", "open_po_qty")
STOCK_ATTRIBUTES = ("on_hand_qty", "quality_hold_qty")
SHOWN_IN_SUMMARY = 3  # rows named in an aggregated signal's sentence; all of them stay in `values`


def _days_before(as_of: str, other: Any) -> int | None:
    try:
        return (date.fromisoformat(as_of) - date.fromisoformat(str(other)[:10])).days
    except (TypeError, ValueError):
        return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _who(entity: dict[str, Any]) -> str:
    return " ".join(str(v) for v in entity.values() if v)


def detect(evidence: list[EvidenceItem], as_of: str, cfg: AgentConfig) -> list[Signal]:
    signals: list[Signal] = []
    tol = cfg.tolerance.quantity

    # --- the same fact reported differently by two sources --------------------------------------------------------
    groups: dict[tuple, dict[str, EvidenceItem]] = {}
    for e in evidence:
        if _is_number(e.value):
            key = (e.attribute, tuple(sorted((k, str(v)) for k, v in e.entity.items())))
            groups.setdefault(key, {}).setdefault(e.source_system, e)
    for (attribute, _), by_source in sorted(groups.items(), key=lambda kv: str(kv[0])):
        items = list(by_source.values())
        comparable = [e for e in items if e.unit is None or e.unit == items[0].unit or items[0].unit is None]
        if len({e.source_system for e in comparable}) < 2:
            continue
        values = [e.value for e in comparable]
        if max(values) - min(values) > tol:
            entity = comparable[0].entity
            signals.append(Signal(
                kind="source_disagreement", key=f"{attribute} {_who(entity)}", entity=entity, evidence_ids=[e.id for e in comparable],
                values=[{"source": e.source_system, "value": e.value, "unit": e.unit, "evidence_id": e.id} for e in comparable],
                summary=f"{attribute} {_who(entity)}: " + " vs ".join(f"{e.source_system} {e.value:g}" for e in comparable)))

    # --- open PO lines that look like repeats of one another ---------------------------------------------------------
    lines: dict[tuple, dict[str, EvidenceItem]] = {}
    for e in evidence:
        if e.attribute == "open_po_qty":
            key = (e.entity.get("po_id"), e.entity.get("material_id"), e.detail.get("promised_date"))
            lines.setdefault(key, {}).setdefault(e.entity["po_line_id"], e)
    for (po_id, material, promised), by_line in sorted(lines.items(), key=lambda kv: str(kv[0])):
        if len(by_line) > 1:
            items = [by_line[k] for k in sorted(by_line)]
            signals.append(Signal(
                kind="possible_duplicate", key=f"{po_id} {material} {promised}", entity={"material_id": material, "po_id": po_id},
                evidence_ids=[e.id for e in items],
                values=[{"po_line_id": e.entity["po_line_id"], "qty_ordered": e.value, "qty_received": e.detail.get("qty_received"),
                         "promised_date": promised, "evidence_id": e.id} for e in items],
                summary=f"{len(items)} open lines on {po_id} for {material} promised {promised}: "
                        + ", ".join(f"{e.entity['po_line_id']} ({e.value:g})" for e in items)))

    # --- stale system records, old physical counts, quantities with no unit (one signal per source) ----------------------
    stale: dict[str, dict[tuple, tuple[int, EvidenceItem]]] = {}
    old: dict[str, dict[tuple, tuple[int, str, EvidenceItem]]] = {}
    unitless: dict[str, dict[str, EvidenceItem]] = {}
    for e in evidence:
        if e.source_system == "erp_sql" and e.attribute in SYSTEM_RECORD_ATTRIBUTES:
            d = _days_before(as_of, e.as_of)
            if d is not None and d > cfg.stale_record_after_days:
                stale.setdefault(e.source_system, {}).setdefault((e.attribute.split("_")[0], *sorted(e.entity.items(), key=str)), (d, e))
        if e.attribute == "on_hand_qty":
            counted = e.detail.get("last_counted") or e.detail.get("last_physical_count_date")
            d = _days_before(as_of, counted)
            if d is not None and d > cfg.stale_count_after_days:
                old.setdefault(e.source_system, {}).setdefault(tuple(sorted(e.entity.items(), key=str)), (d, str(counted)[:10], e))
        if e.attribute in STOCK_ATTRIBUTES and _is_number(e.value) and e.unit is None:
            unitless.setdefault(e.source_system, {}).setdefault(str(e.entity.get("store_id")), e)

    for source, rows in sorted(stale.items()):
        ordered = sorted(rows.values(), key=lambda r: -r[0])
        named = "; ".join(f"{_who(e.entity)} ({e.attribute} updated {e.as_of}, {d} days)" for d, e in ordered[:SHOWN_IN_SUMMARY])
        signals.append(Signal(
            kind="stale_record", key=source, evidence_ids=[e.id for _, e in ordered],
            values=[{"entity": e.entity, "attribute": e.attribute, "as_of": e.as_of, "days_old": d} for d, e in ordered],
            summary=f"{len(ordered)} {source} record(s) not updated within {cfg.stale_record_after_days} days of {as_of}. Oldest: {named}."))
    for source, rows in sorted(old.items()):
        ordered = sorted(rows.values(), key=lambda r: -r[0])
        named = "; ".join(f"{_who(e.entity)} counted {c} ({d} days)" for d, c, e in ordered[:SHOWN_IN_SUMMARY])
        signals.append(Signal(
            kind="old_count", key=source, evidence_ids=[e.id for _, _, e in ordered],
            values=[{"entity": e.entity, "last_counted": c, "days_old": d} for d, c, e in ordered],
            summary=f"{len(ordered)} {source} stock row(s) last counted more than {cfg.stale_count_after_days} days before {as_of}. Oldest: {named}."))
    for source, by_store in sorted(unitless.items()):
        stores = sorted(by_store)
        signals.append(Signal(
            kind="unit_missing", key=source, evidence_ids=[e.id for e in by_store.values()], values=[{"store_id": s} for s in stores],
            summary=f"{source} quantities for {', '.join(stores)} state no unit."))
    return signals
