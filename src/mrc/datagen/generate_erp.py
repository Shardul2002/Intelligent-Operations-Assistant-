"""Seeded, config-driven generator for erp_database (DR-G1, DR-G6).

Populates src/mrc/mcp_servers/erp_sql/schema.sql into data/erp_database.db,
scoped by configs/world.yaml (num_projects etc. - start small per
instructions.md section 2: "QF1 with SQL only" before widening).

This is a FIRST PASS covering only what QF1/QF2 need end to end:
materials, suppliers, material_approved_suppliers, stores, projects,
project_milestones, bom_lines, stock, reservations, purchase_orders,
po_lines, po_line_date_history, goods_receipts, transfers, status_map.

Per DR-G2, structured tables are generated from code (no LLM paraphrase step
here - that's only for the text sources: docs/emails/chat_notes).

Planted mess in this pass (logged to data/truth/defects.json, DR-G7):
  - one project with no BOM lines (CH9)
  - one duplicate PO line (ERP mess table, section 7.1)
  - one stale stock row (CH3)
  - one PO line with a date revision history (CH7-adjacent, QF4)
  - two planted shortages on the last project that has a BOM: lines whose stock is cut to a fraction of the
    requirement, so a readiness question can answer NO (D30). Chosen from materials no other project uses, with
    an open PO line, so the other projects' numbers do not move. Done after every random draw: no new draws.

NOTE: this writes a *partial* data/truth/ file covering only the planted
items above. It is not the full DR-G4 hidden ground-truth schema (true
stock/arrival/alias/clause tables) - that is a separate, not-yet-built
deliverable. Do not treat defects.json as satisfying DR-G4.

Usage:
    python -m mrc.datagen.generate_erp --config configs/world.yaml
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = REPO_ROOT / "src/mrc/mcp_servers/erp_sql/schema.sql"
DEFAULT_CONFIG = REPO_ROOT / "configs/world.yaml"
DEFAULT_DB = REPO_ROOT / "data/erp_database.db"
DEFAULT_TRUTH = REPO_ROOT / "data/truth/defects.json"

MATERIAL_CATEGORIES = [
    ("Copper Busbar", "electrical", "kg"),
    ("MS Plate 25mm", "raw_metal", "kg"),
    ("SS Fastener M10", "fastener", "pcs"),
    ("Control Relay 24V", "electrical", "pcs"),
    ("Cable Gland PG16", "electrical", "pcs"),
    ("Aluminium Sheet 3mm", "raw_metal", "kg"),
    ("Terminal Block 4P", "electrical", "pcs"),
    ("Hex Bolt M12x50", "fastener", "pcs"),
    ("PVC Conduit 25mm", "consumable", "m"),
    ("Gasket Sheet 3mm", "consumable", "sheet"),
]

SUPPLIER_NAMES = [
    ("Tata Steel Ltd", ["TATA STEEL LTD", "Tata Steel"]),
    ("Larsen Electricals", ["L&T Electricals", "Larsen Elec"]),
    ("Siddharth Fasteners", []),
    ("Apex Cable Co", ["Apex Cables"]),
    ("Bharat Alloys", []),
    ("Precision Components Pvt Ltd", ["Precision Comp"]),
    ("Global Gasket Supplies", []),
    ("Kestrel Approved Vendor 8", []),
]

PROJECT_NAMES = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]
PROJECT_TYPES = ["A", "B", "C"]
STORE_NAMES = [("STORE-A", "Plant 1 - Pune"), ("STORE-B", "Plant 2 - Chennai"), ("STORE-C", "Central Warehouse - Nagpur")]


def iso(d: date) -> str:
    return d.isoformat()


@dataclass
class World:
    as_of: date
    num_projects: int
    num_materials: int
    num_suppliers: int
    num_stores: int
    bom_min: int
    bom_max: int
    seed: int


def load_world(config_path: Path) -> World:
    cfg = yaml.safe_load(config_path.read_text())
    scope = cfg["scope"]
    return World(
        as_of=date.fromisoformat(cfg["as_of"]),
        num_projects=scope["num_projects"],
        num_materials=scope["num_materials"],
        num_suppliers=scope["num_suppliers"],
        num_stores=scope["num_stores"],
        bom_min=scope["bom_lines_per_project_min"],
        bom_max=scope["bom_lines_per_project_max"],
        seed=cfg["seed"],
    )


def generate(world: World, db_path: Path, truth_path: Path) -> None:
    rng = random.Random(world.seed)
    defects: list[dict] = []

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA_PATH.read_text())
    cur = conn.cursor()

    as_of = world.as_of
    now_str = iso(as_of)

    # --- status_map -----------------------------------------------------
    status_rows = [
        ("PRJ-ACTIVE", "projects.status", "ACTIVE", "Project in progress"),
        ("PRJ-HOLD", "projects.status", "ON_HOLD", "Project paused"),
        ("PO-OPEN", "purchase_orders.status", "OPEN", "PO placed, not fully received"),
        ("PO-CLOSED", "purchase_orders.status", "CLOSED", "PO fully received"),
        ("POL-40", "po_lines.status", "OPEN", "Legacy code seen in old ERP export"),
        ("POL-OPEN", "po_lines.status", "OPEN", "Line not yet received"),
        ("POL-RECEIVED", "po_lines.status", "RECEIVED", "Line fully received"),
        ("RSV-ACTIVE", "reservations.status", "ACTIVE", "Reservation holds stock"),
        ("RSV-RELEASED", "reservations.status", "RELEASED", "Reservation released"),
        ("TRF-COMPLETE", "transfers.status", "COMPLETE", "Transfer completed"),
    ]
    cur.executemany(
        "INSERT INTO status_map (code, domain, canonical_value, description) VALUES (?,?,?,?)",
        status_rows,
    )

    # --- stores -----------------------------------------------------------
    stores = STORE_NAMES[: world.num_stores]
    cur.executemany("INSERT INTO stores (store_id, name, location) VALUES (?,?,?)",
                     [(sid, name.split(" - ")[0], name.split(" - ")[1]) for sid, name in stores])

    # --- suppliers ----------------------------------------------------------
    suppliers = []
    for i in range(world.num_suppliers):
        name, aliases = SUPPLIER_NAMES[i % len(SUPPLIER_NAMES)]
        sid = f"SUP-{1000 + i}"
        suppliers.append(sid)
        cur.execute(
            "INSERT INTO suppliers (supplier_id, name, alias_names, country, "
            "default_lead_time_days, is_approved, last_updated) VALUES (?,?,?,?,?,?,?)",
            (sid, name, json.dumps(aliases), "India", rng.randint(7, 45), 1, now_str),
        )

    # --- materials ----------------------------------------------------------
    materials = []
    for i in range(world.num_materials):
        name, category, uom = MATERIAL_CATEGORIES[i % len(MATERIAL_CATEGORIES)]
        mid = f"MAT-{200 + i:04d}"
        materials.append((mid, uom))
        cur.execute(
            "INSERT INTO materials (material_id, name, description, category, uom_default, "
            "min_order_qty, is_active, last_updated) VALUES (?,?,?,?,?,?,?,?)",
            (mid, f"{name} (var {i})", f"Generated material {i}", category, uom,
             rng.choice([10, 25, 50, 100]), 1, now_str),
        )

    # --- material_approved_suppliers ----------------------------------------
    for mid, _ in materials:
        for sid in rng.sample(suppliers, k=min(2, len(suppliers))):
            cur.execute(
                "INSERT INTO material_approved_suppliers (material_id, supplier_id, is_approved, "
                "approved_since, notes) VALUES (?,?,?,?,?)",
                (mid, sid, 1, iso(as_of - timedelta(days=rng.randint(60, 500))), None),
            )

    # --- projects + milestones + bom_lines -----------------------------------
    project_ids = []
    missing_bom_project = None
    for i in range(world.num_projects):
        pid = f"PRJ-{1000 + i}"
        project_ids.append(pid)
        name = PROJECT_NAMES[i % len(PROJECT_NAMES)]
        ptype = PROJECT_TYPES[i % len(PROJECT_TYPES)]
        aliases = [f"{name} Phase 2"] if i == 0 else []
        cur.execute(
            "INSERT INTO projects (project_id, name, alias_names, project_type, customer_name, "
            "contract_id, status, last_updated) VALUES (?,?,?,?,?,?,?,?)",
            (pid, name, json.dumps(aliases), ptype, f"{name} Customer Pvt Ltd",
             f"CTR-{pid}", "PRJ-ACTIVE", now_str),
        )
        ms_id = f"MS-{pid}-DISPATCH"
        due = as_of + timedelta(days=rng.randint(10, 45))
        cur.execute(
            "INSERT INTO project_milestones (milestone_id, project_id, milestone_name, due_date, "
            "milestone_type, last_updated) VALUES (?,?,?,?,?,?)",
            (ms_id, pid, "Dispatch", iso(due), "dispatch", now_str),
        )

        # Plant CH9: last project in the list gets no BOM lines at all.
        if i == world.num_projects - 1:
            missing_bom_project = pid
            continue

        n_lines = rng.randint(world.bom_min, world.bom_max)
        chosen = rng.sample(materials, k=min(n_lines, len(materials)))
        for j, (mid, uom) in enumerate(chosen):
            bom_id = f"BOM-{pid}-{j:03d}"
            cur.execute(
                "INSERT INTO bom_lines (bom_line_id, project_id, material_id, qty_required, uom, "
                "milestone_id, last_updated) VALUES (?,?,?,?,?,?,?)",
                (bom_id, pid, mid, round(rng.uniform(5, 500), 1), uom, ms_id, now_str),
            )

    if missing_bom_project:
        defects.append({
            "id": "DEF-001", "type": "missing_bom", "ch_tag": "CH9",
            "location": f"bom_lines (project_id={missing_bom_project})",
            "description": f"{missing_bom_project} has zero BOM lines by design.",
        })

    # --- stock (incl. one stale row, CH3) ------------------------------------
    stale_stock_id = None
    for store_id, _ in stores:
        for mid, uom in materials:
            stock_id = f"STK-{mid}-{store_id}"
            qty = round(rng.uniform(0, 800), 1)
            hold = round(qty * rng.choice([0, 0, 0, 0.1]), 1)
            updated = now_str
            if stale_stock_id is None and store_id == stores[0][0] and mid == materials[0][0]:
                stale_stock_id = stock_id
                updated = iso(as_of - timedelta(days=21))  # planted staleness
            cur.execute(
                "INSERT INTO stock (stock_id, store_id, material_id, qty_on_hand, uom, "
                "qty_quality_hold, last_updated, last_physical_count_date) VALUES (?,?,?,?,?,?,?,?)",
                (stock_id, store_id, mid, qty, uom, hold, updated,
                 iso(as_of - timedelta(days=rng.randint(1, 40)))),
            )

    if stale_stock_id:
        defects.append({
            "id": "DEF-002", "type": "stale_row", "ch_tag": "CH3",
            "location": f"stock (stock_id={stale_stock_id})",
            "description": "last_updated is 21 days before as_of while other rows are current.",
        })

    # --- reservations ---------------------------------------------------------
    for i, pid in enumerate(project_ids[:-1] if missing_bom_project else project_ids):
        mid, uom = materials[i % len(materials)]
        store_id = stores[i % len(stores)][0]
        cur.execute(
            "INSERT INTO reservations (reservation_id, material_id, store_id, project_id, "
            "qty_reserved, uom, status, created_at, last_updated) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"RSV-{1000+i}", mid, store_id, pid, round(rng.uniform(5, 100), 1), uom,
             "RSV-ACTIVE", now_str, now_str),
        )

    # --- purchase_orders / po_lines (incl. duplicate line + date revision) ---
    dup_line_id = None
    revised_line_id = None
    for i, sid in enumerate(suppliers):
        po_id = f"PO-{4000+i}"
        cur.execute(
            "INSERT INTO purchase_orders (po_id, supplier_id, status, created_at, last_updated) "
            "VALUES (?,?,?,?,?)",
            (po_id, sid, "PO-OPEN", iso(as_of - timedelta(days=rng.randint(5, 30))), now_str),
        )
        mid, uom = materials[i % len(materials)]
        promised = as_of + timedelta(days=rng.randint(3, 40))
        line_id = f"{po_id}-1"
        cur.execute(
            "INSERT INTO po_lines (po_line_id, po_id, material_id, qty_ordered, uom, unit_price, "
            "currency, promised_date, status, last_updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (line_id, po_id, mid, round(rng.uniform(50, 1000), 1), uom,
             round(rng.uniform(100, 5000), 2), "INR", iso(promised), "POL-OPEN", now_str),
        )

        if i == 0:
            # Plant: duplicate PO line (same po_id/material, distinct line id) - ERP mess.
            dup_line_id = f"{po_id}-1-DUP"
            cur.execute(
                "INSERT INTO po_lines (po_line_id, po_id, material_id, qty_ordered, uom, unit_price, "
                "currency, promised_date, status, last_updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (dup_line_id, po_id, mid, round(rng.uniform(50, 1000), 1), uom,
                 round(rng.uniform(100, 5000), 2), "INR", iso(promised), "POL-OPEN", now_str),
            )

        if i == 1:
            # Plant: a date revision history entry for QF4 / CH7-adjacent scoring.
            revised_line_id = line_id
            old_promised = promised - timedelta(days=10)
            cur.execute(
                "INSERT INTO po_line_date_history (history_id, po_line_id, previous_promised_date, "
                "new_promised_date, changed_at, reason) VALUES (?,?,?,?,?,?)",
                (f"POH-{1000+i}", line_id, iso(old_promised), iso(promised),
                 iso(as_of - timedelta(days=2)), "Supplier pushed out due to raw material delay"),
            )

        if rng.random() < 0.4:
            cur.execute(
                "INSERT INTO goods_receipts (receipt_id, po_line_id, store_id, qty_received, uom, "
                "receipt_date) VALUES (?,?,?,?,?,?)",
                (f"GR-{1000+i}", line_id, stores[0][0], round(rng.uniform(10, 200), 1), uom,
                 iso(as_of - timedelta(days=rng.randint(1, 10)))),
            )

    if dup_line_id:
        defects.append({
            "id": "DEF-003", "type": "duplicate_po_line", "ch_tag": "section_7.1_planted_mess",
            "location": f"po_lines (po_line_id={dup_line_id})",
            "description": "Duplicate of the first line on PO-4000 for the same material - "
                            "must not be double-counted in availability waterfall.",
        })
    if revised_line_id:
        defects.append({
            "id": "DEF-004", "type": "date_revision", "ch_tag": "CH7_adjacent/QF4",
            "location": f"po_line_date_history (po_line_id={revised_line_id})",
            "description": "promised_date was revised once; po_lines.promised_date holds only "
                            "the latest value, history is in po_line_date_history.",
        })

    # --- planted shortages (D30): stock cut below the requirement of two lines of one project ----------------
    SHORT_FRACTION = 0.4  # usable stock left, as a share of the requirement
    SPLIT = (0.5, 0.3)    # share of the remaining usable stock in the first and second store; the last takes the rest
    with_bom = [p for p in project_ids if p != missing_bom_project]
    if with_bom:
        short_pid = with_bom[-1]
        lines = cur.execute("SELECT material_id, qty_required FROM bom_lines WHERE project_id=? ORDER BY bom_line_id",
                            (short_pid,)).fetchall()
        used_elsewhere = {r[0] for r in cur.execute("SELECT material_id FROM bom_lines WHERE project_id<>?", (short_pid,))}
        has_po = {r[0] for r in cur.execute("SELECT material_id FROM po_lines")}
        targets = [(m, q) for m, q in lines if m not in used_elsewhere and m in has_po][:2]
        for n, (mid, required) in enumerate(targets):
            target = round(required * SHORT_FRACTION, 1)
            shares = [round(target * SPLIT[0], 1), round(target * SPLIT[1], 1)]
            shares.append(round(target - sum(shares), 1))
            for (store_id, _), qty in zip(stores, shares + [0.0] * max(0, len(stores) - 3)):
                cur.execute("UPDATE stock SET qty_on_hand=?, qty_quality_hold=0 WHERE material_id=? AND store_id=?",
                            (qty, mid, store_id))
            po = cur.execute("SELECT po_line_id, promised_date FROM po_lines WHERE material_id=? AND po_line_id NOT LIKE '%-DUP' "
                             "ORDER BY po_line_id LIMIT 1", (mid,)).fetchone()
            defects.append({
                "id": f"DEF-{5 + n:03d}", "type": "planted_shortage", "ch_tag": "shortage",
                "location": f"stock (material_id={mid}); bom_lines (project_id={short_pid})",
                "description": f"Usable stock of {mid} cut to {target} (= {SHORT_FRACTION:.0%} of the {required} the project needs); "
                               f"the only open PO line {po[0]} is promised {po[1]}.",
                "project_id": short_pid, "material_id": mid, "required": required, "usable_now": target,
                "open_po_line": po[0], "open_po_promised": po[1],
            })

    # --- transfers (light) ------------------------------------------------
    if world.num_stores >= 2:
        mid, uom = materials[0]
        cur.execute(
            "INSERT INTO transfers (transfer_id, material_id, from_store_id, to_store_id, qty, uom, "
            "status, transfer_date) VALUES (?,?,?,?,?,?,?,?)",
            ("TRF-0001", mid, stores[0][0], stores[1][0], 25.0, uom, "TRF-COMPLETE",
             iso(as_of - timedelta(days=5))),
        )

    conn.commit()
    conn.close()

    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({
        "as_of": now_str,
        "seed": world.seed,
        "note": "Partial defect log for this generator pass only - not the full DR-G4 truth schema.",
        "defects": defects,
    }, indent=2))

    print(f"Wrote {db_path} ({world.num_projects} projects, {world.num_materials} materials, "
          f"{world.num_suppliers} suppliers, {world.num_stores} stores)")
    print(f"Wrote {truth_path} ({len(defects)} planted defects logged)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--truth", type=Path, default=DEFAULT_TRUTH)
    parser.add_argument("--seed", type=int, default=None, help="Override the seed in configs/world.yaml (DR-G1)")
    args = parser.parse_args()

    world = load_world(args.config)
    if args.seed is not None:
        world.seed = args.seed
    generate(world, args.db, args.truth)


if __name__ == "__main__":
    main()
