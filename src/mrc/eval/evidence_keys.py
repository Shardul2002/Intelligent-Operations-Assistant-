"""What evidence a run actually retrieved, written in the vocabulary scenario cards use for `required_evidence`
(e.g. `erp.stock:MAT-0200`, `doc_store.clause:CTR-PRJ-1000/4.1/v2`). Built from the trace's tool calls, by code, with
the same mappers the agent used, so the scorer and the agent cannot disagree about what a result contained.
"""

from __future__ import annotations

import json
import re
from typing import Any

from mrc.agent.mappers import EvidenceFactory, map_result


def _ok(payload: str) -> bool:
    """A call that reached the data: rows, or a valid query with none ('empty'). An error result retrieved nothing."""
    try:
        data = json.loads(payload)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    err = data.get("error")
    return err is None or (isinstance(err, dict) and err.get("code") == "empty")


def _from_args(server: str, tool: str, args: dict[str, Any]) -> set[str]:
    """Keys implied by what was asked for, so a query that legitimately returned no rows still counts as looked at."""
    keys: set[str] = set()
    mats = [m for m in args.get("material_ids") or [] if isinstance(m, str)]
    if server == "erp_sql":
        if tool == "get_stock":
            keys |= {f"erp.stock:{m}" for m in mats}
        elif tool == "get_reservations":
            keys |= {f"erp.reservations:{m}" for m in mats}
        elif tool == "get_open_pos":
            keys |= {f"erp.po_lines:open,material={m}" for m in mats}
        elif tool == "get_bom" and args.get("project_id"):
            keys.add(f"erp.bom_lines:{args['project_id']}")
        elif tool == "get_project" and args.get("project_id"):
            keys.add(f"erp.projects:{args['project_id']}")
        elif tool == "find_projects" and args.get("project_type"):
            keys.add(f"erp.projects~type={args['project_type']}")
    elif server == "doc_store" and tool == "list_versions" and args.get("contract_id"):
        keys.add(f"doc_store.list_versions:{args['contract_id']}")
    elif server == "chat_notes" and tool == "get_chat_thread" and args.get("thread_id"):
        keys.add(f"chat.thread:{str(args['thread_id']).upper()}")
    elif server == "chat_notes" and tool == "get_meeting_minutes" and args.get("minutes_id"):
        keys.add(f"chat.minutes:{str(args['minutes_id']).upper()}")
    elif server == "excel_files" and tool == "read_table" and args.get("workbook"):
        keys.add(f"excel.workbook:{str(args['workbook']).removesuffix('.xlsx')}")
    elif server == "emails" and tool == "get_thread" and args.get("thread_id"):
        keys.add(f"email.thread:{str(args['thread_id']).upper()}")
    elif server == "emails" and tool == "list_threads_for_po":
        number = re.search(r"(\d{4})", str(args.get("po_id", "")))
        if number:
            keys.add("email.po:PO-" + number.group(1))
    return keys


def _from_item(item) -> set[str]:
    e, ref = item.entity, item.source_ref
    if item.source_system == "excel_files" and e.get("material_id"):
        return {f"excel.{ref.get('workbook')}!{ref.get('sheet')} (material={e['material_id']})"}
    if item.source_system == "doc_store":
        if item.attribute == "contract_clause":
            return {f"doc_store.clause:{e['contract_id']}/{e['clause']}/v{e['version']}"}
        if item.attribute == "contract_version":
            return {f"doc_store.list_versions:{e['contract_id']}"}
        return set()
    if item.source_system != "erp_sql":
        return set()
    key = ref.get("key")
    if item.attribute == "project" or item.attribute == "dispatch_date":
        return {f"erp.projects:{e['project_id']}"}
    if item.attribute == "bom_requirement":
        return {f"erp.bom_lines:{e['project_id']}"}
    if item.attribute in ("on_hand_qty", "quality_hold_qty"):
        return {f"erp.stock:{e['material_id']}"}
    if item.attribute == "reserved_qty":
        return {f"erp.reservations:{key}", f"erp.reservations:{e['material_id']}"}
    if item.attribute == "open_po_qty":
        return {f"erp.po_lines:{key}", f"erp.po_lines:open,material={e['material_id']}"}
    return set()


class Retrieved:
    """The evidence keys a run retrieved, plus the material names it saw (for card entries that name a search)."""

    def __init__(self, calls: list[tuple[str, str, dict[str, Any], str]]) -> None:
        self.keys: set[str] = set()
        self.material_names: list[str] = []
        self.material_queries: list[str] = []
        self.evidence = []
        factory = EvidenceFactory()
        for server, tool, args, payload in calls:
            if not _ok(payload):
                continue
            self.keys |= _from_args(server, tool, args)
            if (server, tool) == ("erp_sql", "find_material"):
                self.material_queries.append(str(args.get("query", "")).lower())
            for item in map_result(factory, server, tool, args, payload, "scorer"):
                self.evidence.append(item)
                self.keys |= _from_item(item)
                if item.attribute == "material":
                    self.material_names.append(str(item.value).lower())

    def has(self, required: str) -> bool:
        """Whether one `required_evidence` entry was retrieved. Trailing '# comments' on the card line are ignored."""
        required = required.split("  #")[0].strip()
        if required in self.keys:
            return True
        m = re.fullmatch(r"erp\.materials~'(.+)'", required)
        if m:  # a material search: the agent searched for it, or what it found is named like it
            want = m.group(1).lower()
            return any(want in n for n in self.material_names) or any(q and q in want for q in self.material_queries)
        return False
