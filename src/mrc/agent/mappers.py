"""Tool result -> Evidence Items, by code (design note 5.2). The LLM never types a number into evidence.

One mapper per tool that returns facts the pipeline uses; discovery tools (list_tables, list_workbooks, ...)
produce no evidence. Contract clauses are parsed with regexes into typed terms (dispatch date, contract value,
penalty schedule / rate, cap) - only for GOVERNING clauses, so a superseded value can never reach the Calculator.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from mrc.mcp_servers.textmeta import po_numbers
from mrc.agent.models import EvidenceItem


class EvidenceFactory:
    """Hands out evidence ids (ev_0001, ...) in the order items are created."""

    def __init__(self) -> None:
        self._n = 0

    def make(self, **fields: Any) -> EvidenceItem:
        self._n += 1
        return EvidenceItem(id=f"ev_{self._n:04d}", **fields)


def map_result(f: EvidenceFactory, server: str, tool: str, args: dict[str, Any], payload: str, span: str) -> list[EvidenceItem]:
    """Evidence from one tool result. An error result (or an unmapped tool) yields none."""
    try:
        data = json.loads(payload)
    except ValueError:
        return []
    if not isinstance(data, dict) or "error" in data or "rows" not in data:
        return []
    mapper = _MAPPERS.get((server, tool))
    return mapper(f, data, args, span) if mapper else []


def _item(f: EvidenceFactory, data: dict[str, Any], span: str, *, source: str, attribute: str, entity: dict[str, Any],
          value: Any, unit: str | None = None, as_of: str | None = None, method: str = "tool_row",
          ref: dict[str, Any] | None = None, warnings: list[str] | None = None, detail: dict[str, Any] | None = None,
          quote: str | None = None, confidence: float = 1.0) -> EvidenceItem:
    return f.make(source_system=source, source_ref=ref or {"location": data.get("location")}, attribute=attribute,
                  entity=entity, value=value, unit=unit, as_of=as_of or data.get("as_of"), method=method,
                  confidence=confidence, quote=quote, warnings=list(warnings or []), detail=detail or {},
                  tool_call_span=span)


# ---- erp_sql ----------------------------------------------------------------------

def _projects(f, data, args, span):
    return [_item(f, data, span, source="erp_sql", attribute="project", entity={"project_id": r["project_id"]},
                  value=r["name"], ref={"table": "projects", "key": r["project_id"]},
                  detail={k: r.get(k) for k in ("project_type", "customer_name", "contract_id", "status") if k in r})
            for r in data["rows"]]


def _project_header(f, data, args, span):
    rows = data["rows"]
    out = [_item(f, data, span, source="erp_sql", attribute="project", entity={"project_id": rows[0]["project_id"]},
                 value=rows[0]["name"], ref={"table": "projects", "key": rows[0]["project_id"]},
                 detail={"project_type": rows[0].get("project_type"), "contract_id": rows[0].get("contract_id"),
                         "status": rows[0].get("status")})]
    for r in rows:
        if r.get("milestone_type") == "dispatch" and r.get("due_date"):
            out.append(_item(f, data, span, source="erp_sql", attribute="dispatch_date",
                             entity={"project_id": r["project_id"]}, value=r["due_date"],
                             ref={"table": "project_milestones", "key": r["milestone_id"]}))
    return out


def _bom(f, data, args, span):
    return [_item(f, data, span, source="erp_sql", attribute="bom_requirement",
                  entity={"project_id": args.get("project_id"), "material_id": r["material_id"]},
                  value=r["qty_required"], unit=r["uom"], ref={"table": "bom_lines", "key": r["bom_line_id"]},
                  detail={"milestone_due": r.get("milestone_due"), "material_name": r.get("material_name"),
                          "bom_line_id": r["bom_line_id"]})
            for r in data["rows"]]


def _materials(f, data, args, span):
    return [_item(f, data, span, source="erp_sql", attribute="material", entity={"material_id": r["material_id"]},
                  value=r["name"], unit=r.get("uom_default"), ref={"table": "materials", "key": r["material_id"]})
            for r in data["rows"]]


def _stock(f, data, args, span):
    out = []
    for r in data["rows"]:
        entity = {"material_id": r["material_id"], "store_id": r["store_id"]}
        ref = {"table": "stock", "key": r["stock_id"]}
        detail = {"last_physical_count_date": r.get("last_physical_count_date")}
        for attr, col in (("on_hand_qty", "qty_on_hand"), ("quality_hold_qty", "qty_quality_hold")):
            out.append(_item(f, data, span, source="erp_sql", attribute=attr, entity=entity, value=r[col],
                             unit=r["uom"], as_of=r.get("last_updated"), ref=ref, detail=detail))
    return out


def _reservations(f, data, args, span):
    return [_item(f, data, span, source="erp_sql", attribute="reserved_qty",
                  entity={"material_id": r.get("material_id") or args.get("material_id"),
                          "project_id": r["project_id"], "store_id": r.get("store_id")},
                  value=r["qty_reserved"], unit=r["uom"], as_of=r.get("last_updated"),
                  ref={"table": "reservations", "key": r["reservation_id"]},
                  detail={"status": r["status"], "reservation_id": r["reservation_id"]})
            for r in data["rows"]]


def _open_pos(f, data, args, span):
    return [_item(f, data, span, source="erp_sql", attribute="open_po_qty",
                  entity={"material_id": r.get("material_id") or args.get("material_id"),
                          "po_line_id": r["po_line_id"], "po_id": r["po_id"]},
                  value=r["qty_ordered"], unit=r["uom"], as_of=r.get("last_updated"),
                  ref={"table": "po_lines", "key": r["po_line_id"]},
                  detail={"qty_received": r["qty_received"], "promised_date": r["promised_date"],
                          "supplier_id": r.get("supplier_id")})
            for r in data["rows"]]


# ---- excel_files ----------------------------------------------------------------------

def _excel_stock(f, data, args, span):
    out, warnings = [], data.get("warnings", [])
    for r in data["rows"]:
        if not r.get("material_id"):
            continue
        entity = {"material_id": r["material_id"], "store_id": r.get("store_id")}
        ref = {"workbook": r["workbook"], "sheet": r["sheet"], "row": r["source_row"]}
        detail = {"last_counted": r.get("last_counted"), "file_last_modified": r.get("file_last_modified"),
                  "date_format": r.get("last_counted_format")}
        for attr, col in (("on_hand_qty", "on_hand"), ("quality_hold_qty", "quality_hold")):
            if r.get(col) is not None:
                out.append(_item(f, data, span, source="excel_files", attribute=attr, entity=entity, value=r[col],
                                 unit=r.get(f"{col}_uom"), as_of=r.get("last_counted"), method="cell_read", ref=ref,
                                 warnings=warnings, detail=detail, confidence=0.9))
    return out


# ---- emails ---------------------------------------------------------------------------

def _mail_dates(f, data, args, span):
    """One item per date written in a message (quoted earlier mail included, flagged), for each purchase order the thread is about.
    Only what code found: whether the date is a promise, a hope or an offer is the reader's call (the cues travel with the item)."""
    rows = data["rows"]
    pos = po_numbers(" ".join(f"{r.get('subject', '')} {r.get('body', '')}" for r in rows))
    out = []
    for r in rows:
        for d in r.get("mentioned_dates") or []:
            for n in sorted(pos):
                out.append(_item(f, data, span, source="emails", attribute="mail_date", entity={"po_id": f"PO-{n}"}, value=d["date"],
                                 as_of=str(r["sent_at"])[:10], method="mail_text", quote=d.get("sentence"),
                                 ref={"thread": r["thread_id"], "message": r["message_id"]},
                                 detail={"message_id": r["message_id"], "thread_id": r["thread_id"], "sent_at": r["sent_at"],
                                         "direction": r["direction"], "in_quote": d["in_quote"], "written": d["text"], "cues": r.get("cues") or {}}))
    return out


# ---- doc_store -------------------------------------------------------------------------

def _clauses(f, data, args, span):
    out = []
    for r in data["rows"]:
        entity = {"contract_id": r["contract_id"], "clause": r["clause"], "version": r["version"]}
        ref = {"file": r["file"], "page": r["page"], "clause": r["clause"], "version": r["version"]}
        detail = {"status": r["status"], "effective_date": r["effective_date"], "document": r["document"]}
        out.append(_item(f, data, span, source="doc_store", attribute="contract_clause", entity=entity,
                         value=r["text"], ref=ref, detail=detail, as_of=r["effective_date"], method="clause_text",
                         warnings=data.get("warnings", []) if r.get("contains_table_text") else []))
        if r["status"] == "governing":  # superseded text is kept as evidence above but never parsed into terms
            for attr, value, unit in parse_terms(r["clause"], r["text"]):
                out.append(_item(f, data, span, source="doc_store", attribute=attr, entity=entity, value=value,
                                 unit=unit, ref=ref, detail=detail, as_of=r["effective_date"], method="clause_parse",
                                 quote=" ".join(r["text"].split())[:300]))
    return out


def _versions(f, data, args, span):
    return [_item(f, data, span, source="doc_store", attribute="contract_version",
                  entity={"contract_id": r["contract_id"], "version": r["version"]}, value=r["document"],
                  ref={"file": r["file"]}, as_of=r["effective_date"], method="document_header",
                  detail={"status": r["status"], "supersedes_clauses": r["supersedes_clauses"],
                          "supersedes_version": r["supersedes_version"]})
            for r in data["rows"]]


_DATE = re.compile(r"on or before (\d{1,2}) (\w+) (\d{4})")
_VALUE = re.compile(r"Contract Value is INR ([\d,]+)")
_RATE = re.compile(r"damages of ([\d.]+)% of the Contract Value for each full week")
_CAP = re.compile(r"shall not exceed ([\d.]+)% of the Contract Value")
_BAND = re.compile(r"^(\d+)(?: or more)?$")
_PCT = re.compile(r"^([\d.]+)%$")
_ROW = re.compile(r"^(\d+)(?: or more)?\s+([\d.]+)%$")  # a whole table row on one line


def parse_terms(clause: str, text: str) -> list[tuple[str, Any, str | None]]:
    """(attribute, value, unit) terms found in a governing clause's text."""
    flat = " ".join(text.split())
    if clause == "2.1" and (m := _DATE.search(flat)):
        day = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%d %B %Y").date().isoformat()
        return [("contract_dispatch_date", day, None)]
    if clause == "3.1" and (m := _VALUE.search(flat)):
        return [("contract_value", float(m.group(1).replace(",", "")), "INR")]
    if clause == "4.1":
        if m := _RATE.search(flat):
            return [("penalty_rate_pct_per_week", float(m.group(1)), "%")]
        lines = [ln.strip() for ln in text.splitlines()]
        schedule = [{"min_weeks": int(b.group(1)), "pct": float(p.group(1))}
                    for ln, nxt in zip(lines, lines[1:]) if (b := _BAND.match(ln)) and (p := _PCT.match(nxt))]
        # PDF libraries lay a table out as a cell per line (above) or a row per line (pypdf 7)
        schedule += [{"min_weeks": int(r.group(1)), "pct": float(r.group(2))} for ln in lines if (r := _ROW.match(ln))]
        return [("penalty_schedule", schedule, "%")] if schedule else []
    if clause == "4.2" and (m := _CAP.search(flat)):
        return [("penalty_cap_pct", float(m.group(1)), "%")]
    return []


_MAPPERS = {
    ("erp_sql", "find_projects"): _projects,
    ("erp_sql", "get_project"): _project_header, ("erp_sql", "get_bom"): _bom,
    ("erp_sql", "find_material"): _materials,
    ("erp_sql", "get_stock"): _stock, ("erp_sql", "get_reservations"): _reservations,
    ("erp_sql", "get_open_pos"): _open_pos,
    ("excel_files", "read_table"): _excel_stock,
    ("doc_store", "get_clauses"): _clauses, ("doc_store", "list_versions"): _versions,
    ("emails", "get_thread"): _mail_dates,
}
