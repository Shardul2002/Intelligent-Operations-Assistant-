"""Evidence built from real tool output, as an agent run would have gathered it (shared by the agent tests)."""

import json

from mrc.agent.mappers import EvidenceFactory, map_result
from mrc.mcp_servers.doc_store import queries as dq
from mrc.mcp_servers.erp_sql import queries as eq
from mrc.mcp_servers.excel_files import queries as xq

AS_OF = "2026-10-19"
STORES = ("stores_stock_STORE-A", "stores_stock_STORE-B", "stores_stock_STORE-C")


def evidence_from(calls):
    """calls: [(server, tool, args, envelope)] -> Evidence Items, ids in order."""
    factory, out = EvidenceFactory(), []
    for server, tool, args, envelope in calls:
        out += map_result(factory, server, tool, args, json.dumps(envelope), "span")
    return out


def excel(material_ids):
    return [("excel_files", "read_table", {"workbook": w}, xq.read_table(w, material_ids=material_ids)) for w in STORES]


def stock_calls(material_ids):
    return [("erp_sql", "get_stock", {}, eq.get_stock_bulk(material_ids)),
            ("erp_sql", "get_reservations", {}, eq.get_reservations_bulk(material_ids)),
            ("erp_sql", "get_open_pos", {}, eq.get_open_pos_bulk(material_ids))]


def runway_calls():
    ids = ["MAT-0211"]
    return ([("erp_sql", "find_projects", {}, eq.find_projects(None, "B")), ("erp_sql", "find_material", {}, eq.find_material("MS Plate")),
             ("erp_sql", "get_bom", {"project_id": "PRJ-1001"}, eq.get_bom("PRJ-1001"))] + stock_calls(ids) + excel(ids))


def dispatch_calls():
    bom = eq.get_bom("PRJ-1000")
    ids = [r["material_id"] for r in bom["rows"]]
    return ([("erp_sql", "get_project", {}, eq.get_project("PRJ-1000")), ("erp_sql", "get_bom", {"project_id": "PRJ-1000"}, bom)]
            + stock_calls(ids) + excel(ids))


def penalty_calls():
    return [("erp_sql", "get_project", {}, eq.get_project("PRJ-1000")),
            ("doc_store", "list_versions", {}, dq.list_versions("CTR-PRJ-1000")),
            ("doc_store", "get_clauses", {}, dq.get_clauses("CTR-PRJ-1000"))]
