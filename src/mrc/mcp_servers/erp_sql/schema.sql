-- ============================================================================
-- Provenance Operations Assistant - erp_database schema
-- Maps to requirements.md section 7.3 (ERP schema sketch) and DR-G4/DR-G1.
-- Target: SQLite (TR-5). All quantities carry explicit uom; conversion happens
-- only through supply_calc.convert_units (instructions.md section 3) - this
-- schema never assumes a base unit.
-- Dates are ISO 8601 TEXT (instructions.md section 3, "Dates").
-- `last_updated` / `*_date` fields exist specifically to support CH2 (conflict)
-- and CH3 (staleness) scoring - do not drop them to "simplify".
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- status_map: raw ERP status codes -> canonical meaning (planted mess: codes
-- needing mapping, per requirements.md 7.1 row 1 "Planted mess").
-- ----------------------------------------------------------------------------
CREATE TABLE status_map (
    code            TEXT PRIMARY KEY,      -- raw code as it appears in source tables, e.g. 'PO-40'
    domain          TEXT NOT NULL,         -- which table/column this code belongs to, e.g. 'po_lines.status'
    canonical_value TEXT NOT NULL,         -- normalised meaning, e.g. 'OPEN'
    description     TEXT
);

-- ----------------------------------------------------------------------------
-- materials
-- ----------------------------------------------------------------------------
CREATE TABLE materials (
    material_id     TEXT PRIMARY KEY,      -- e.g. 'MAT-0231'
    name            TEXT NOT NULL,         -- e.g. 'Copper Busbar 25x5mm'
    description     TEXT,
    category        TEXT,                  -- e.g. 'raw_metal', 'electrical', 'fastener'
    uom_default     TEXT NOT NULL,         -- default/reporting unit for this material, e.g. 'kg'
    min_order_qty   REAL,                  -- MOQ, used by Recommender feasibility (FR-A2)
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    last_updated    TEXT NOT NULL          -- ISO 8601
);

-- ----------------------------------------------------------------------------
-- suppliers
-- ----------------------------------------------------------------------------
CREATE TABLE suppliers (
    supplier_id             TEXT PRIMARY KEY,   -- e.g. 'SUP-0012'
    name                    TEXT NOT NULL,      -- canonical name, e.g. 'Tata Steel Ltd'
    alias_names             TEXT,               -- JSON array of known aliases, planted for CH1, e.g. '["TATA STEEL LTD","Tata Steel"]'
    country                 TEXT,
    default_lead_time_days  INTEGER,
    is_approved             INTEGER NOT NULL DEFAULT 0 CHECK (is_approved IN (0,1)), -- on the ASL at all
    last_updated            TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- material_approved_suppliers: junction table.
-- NOT in the project.md 7.3 sketch; added because FR-A2 and the
-- 'switch_to_supplier_S12' infeasible-action example in instructions.md
-- section 6 require per-material ASL status, not just a global supplier flag.
-- Flag for requirements.md update once confirmed.
-- ----------------------------------------------------------------------------
CREATE TABLE material_approved_suppliers (
    material_id     TEXT NOT NULL REFERENCES materials(material_id),
    supplier_id     TEXT NOT NULL REFERENCES suppliers(supplier_id),
    is_approved     INTEGER NOT NULL DEFAULT 1 CHECK (is_approved IN (0,1)),
    approved_since  TEXT,
    notes           TEXT,
    PRIMARY KEY (material_id, supplier_id)
);

-- ----------------------------------------------------------------------------
-- projects
-- ----------------------------------------------------------------------------
CREATE TABLE projects (
    project_id      TEXT PRIMARY KEY,      -- e.g. 'PRJ-1042'
    name            TEXT NOT NULL,         -- e.g. 'Alpha'
    alias_names     TEXT,                  -- JSON array, planted for CH1 e.g. '["Alpha Phase 2"]'
    project_type    TEXT NOT NULL CHECK (project_type IN ('A','B','C')), -- Type A/B/C per project.md glossary
    customer_name   TEXT,
    contract_id     TEXT,                  -- links to doc_store contract (FR-A5, CH8); not a FK, cross-source ref
    status          TEXT NOT NULL,         -- raw status code, see status_map where domain='projects.status'
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- project_milestones
-- ----------------------------------------------------------------------------
CREATE TABLE project_milestones (
    milestone_id    TEXT PRIMARY KEY,      -- e.g. 'MS-1042-03'
    project_id      TEXT NOT NULL REFERENCES projects(project_id),
    milestone_name  TEXT NOT NULL,         -- e.g. 'Dispatch', 'FAT', 'Site delivery'
    due_date        TEXT NOT NULL,
    milestone_type  TEXT,                  -- e.g. 'dispatch', 'internal'
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- bom_lines
-- ----------------------------------------------------------------------------
CREATE TABLE bom_lines (
    bom_line_id     TEXT PRIMARY KEY,      -- e.g. 'BOM-1042-014'
    project_id      TEXT NOT NULL REFERENCES projects(project_id),
    material_id     TEXT NOT NULL REFERENCES materials(material_id),
    qty_required    REAL NOT NULL,
    uom             TEXT NOT NULL,
    milestone_id    TEXT REFERENCES project_milestones(milestone_id), -- phases the requirement, FR-C3
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- stores
-- ----------------------------------------------------------------------------
CREATE TABLE stores (
    store_id        TEXT PRIMARY KEY,      -- e.g. 'STORE-B'
    name            TEXT NOT NULL,
    location        TEXT
);

-- ----------------------------------------------------------------------------
-- stock
-- ----------------------------------------------------------------------------
CREATE TABLE stock (
    stock_id            TEXT PRIMARY KEY,  -- e.g. 'STK-0231-B'
    store_id            TEXT NOT NULL REFERENCES stores(store_id),
    material_id         TEXT NOT NULL REFERENCES materials(material_id),
    qty_on_hand         REAL NOT NULL,
    uom                 TEXT NOT NULL,
    qty_quality_hold    REAL NOT NULL DEFAULT 0, -- overridable by chat/notes per reconciliation.yaml (requirements.md 9.5)
    last_updated        TEXT NOT NULL,
    last_physical_count_date TEXT           -- supports reconciliation preference "latest signed physical count" (9.5)
);

-- ----------------------------------------------------------------------------
-- reservations
-- ----------------------------------------------------------------------------
CREATE TABLE reservations (
    reservation_id  TEXT PRIMARY KEY,      -- e.g. 'RSV-00981'
    material_id     TEXT NOT NULL REFERENCES materials(material_id),
    store_id        TEXT NOT NULL REFERENCES stores(store_id),
    project_id      TEXT NOT NULL REFERENCES projects(project_id),
    qty_reserved    REAL NOT NULL,
    uom             TEXT NOT NULL,
    status          TEXT NOT NULL,         -- raw status code, see status_map where domain='reservations.status'
    created_at      TEXT NOT NULL,
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- purchase_orders
-- ----------------------------------------------------------------------------
CREATE TABLE purchase_orders (
    po_id           TEXT PRIMARY KEY,      -- e.g. 'PO-4471'
    supplier_id     TEXT NOT NULL REFERENCES suppliers(supplier_id),
    status          TEXT NOT NULL,         -- raw status code, see status_map where domain='purchase_orders.status'
    created_at      TEXT NOT NULL,
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- po_lines
-- ----------------------------------------------------------------------------
CREATE TABLE po_lines (
    po_line_id      TEXT PRIMARY KEY,      -- e.g. 'PO-4471-1'
    po_id           TEXT NOT NULL REFERENCES purchase_orders(po_id),
    material_id     TEXT NOT NULL REFERENCES materials(material_id),
    qty_ordered     REAL NOT NULL,
    uom             TEXT NOT NULL,
    unit_price      REAL,
    currency        TEXT,
    promised_date   TEXT NOT NULL,         -- current promised date (latest value; history below)
    status          TEXT NOT NULL,         -- raw status code, see status_map where domain='po_lines.status'
    last_updated    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- po_line_date_history: child of po_lines.
-- NOT an explicit table in the project.md 7.3 sketch, which only notes
-- "(promised_date, revised_date history)" as a parenthetical on po_lines.
-- A single row can't hold a history, so this table stores each revision -
-- needed for QF4 (order reality check) and CH7 (hedged/corrected claims
-- analog on the structured side). Flag for requirements.md update.
-- ----------------------------------------------------------------------------
CREATE TABLE po_line_date_history (
    history_id          TEXT PRIMARY KEY, -- e.g. 'POH-00142'
    po_line_id          TEXT NOT NULL REFERENCES po_lines(po_line_id),
    previous_promised_date TEXT,
    new_promised_date   TEXT NOT NULL,
    changed_at          TEXT NOT NULL,
    reason              TEXT               -- free text if present in source ERP export
);

-- ----------------------------------------------------------------------------
-- goods_receipts
-- ----------------------------------------------------------------------------
CREATE TABLE goods_receipts (
    receipt_id      TEXT PRIMARY KEY,      -- e.g. 'GR-00231'
    po_line_id      TEXT NOT NULL REFERENCES po_lines(po_line_id),
    store_id        TEXT NOT NULL REFERENCES stores(store_id),
    qty_received    REAL NOT NULL,
    uom             TEXT NOT NULL,
    receipt_date    TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- transfers
-- ----------------------------------------------------------------------------
CREATE TABLE transfers (
    transfer_id     TEXT PRIMARY KEY,      -- e.g. 'TRF-00077'
    material_id     TEXT NOT NULL REFERENCES materials(material_id),
    from_store_id   TEXT NOT NULL REFERENCES stores(store_id),
    to_store_id     TEXT NOT NULL REFERENCES stores(store_id),
    qty             REAL NOT NULL,
    uom             TEXT NOT NULL,
    status          TEXT NOT NULL,         -- raw status code, see status_map where domain='transfers.status'
    transfer_date   TEXT NOT NULL
);

-- ----------------------------------------------------------------------------
-- Indexes for the planned erp_sql tool set
-- (get_bom, get_stock, get_reservations, get_open_pos, get_po_history,
--  find_material, find_supplier - requirements.md section 8.2)
-- ----------------------------------------------------------------------------
CREATE INDEX idx_bom_lines_project        ON bom_lines(project_id);
CREATE INDEX idx_bom_lines_material       ON bom_lines(material_id);
CREATE INDEX idx_stock_material           ON stock(material_id);
CREATE INDEX idx_stock_store              ON stock(store_id);
CREATE INDEX idx_reservations_material    ON reservations(material_id);
CREATE INDEX idx_reservations_project     ON reservations(project_id);
CREATE INDEX idx_po_lines_material        ON po_lines(material_id);
CREATE INDEX idx_po_lines_po              ON po_lines(po_id);
CREATE INDEX idx_po_line_date_history_line ON po_line_date_history(po_line_id);
CREATE INDEX idx_goods_receipts_po_line   ON goods_receipts(po_line_id);
CREATE INDEX idx_transfers_material       ON transfers(material_id);
CREATE INDEX idx_materials_name           ON materials(name);
CREATE INDEX idx_suppliers_name           ON suppliers(name);
CREATE INDEX idx_projects_name            ON projects(name);
