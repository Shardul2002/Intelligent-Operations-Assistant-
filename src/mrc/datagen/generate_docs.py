"""Seeded generator for customer-contract documents (DR-G1, DR-G2, DR-G7; CH8).

Vertical slice per instructions.md section 2: customer contracts only (one per project in
data/erp_database.db), not the supplier agreements, specs, SOPs or hold notices listed in
requirements.md section 7.1 - those follow via the same pattern (instructions.md section 9).

Each project gets an original agreement as DOCX (headings, numbered clauses, a milestone
table). Facts that exist in the ERP (customer, dispatch date) are read from it, so the
documents agree with SQL except where a defect is planted on purpose:

  - DOC-001 (CH8): PRJ-1000 (Alpha) also has Amendment No. 1 as a PDF, effective before as_of,
    that SUPERSEDES clauses 2.1 (dispatch date: 15 Nov -> 22 Nov, matching the ERP), 4.1 and
    4.2 (penalty rate and cap, now a table). The original DOCX still carries the old values, so
    a system that reads only the original gets the date, rate and cap wrong.
  - DOC-002 (CH8): every contract's clause 4.3 is conditional (force majeure relief only if
    notified within 5 working days) - the penalty is NOT waived otherwise.
  - DOC-003 (CH5-style layout): Alpha's governing penalty terms live in a table inside the PDF,
    so plain paragraph extraction has to cope with table rows.

Document header block (parsed back by the doc_store server, which has no sidecar file):
    Contract No / Document / Version / Effective date / Supersedes

Truth (data/truth/docs_defects.json) is for src/mrc/eval/ only. Document bytes are not
identical across runs (zip/PDF metadata), the text content is.

Usage:
    python -m mrc.datagen.generate_docs --config configs/world.yaml
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from mrc.datagen.generate_docs_more import generate_more

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO_ROOT / "configs/world.yaml"
DEFAULT_DB = REPO_ROOT / "data/erp_database.db"
DEFAULT_OUT_DIR = REPO_ROOT / "data/docs"
DEFAULT_TRUTH = REPO_ROOT / "data/truth/docs_defects.json"

AMENDED_PROJECT = "PRJ-1000"
ORIGINAL_DISPATCH_SHIFT_DAYS = -7  # original contract date is a week EARLIER than the ERP/amended date
AMENDMENT_EFFECTIVE = "2026-09-20"  # before as_of (2026-10-19)
ORIGINAL_EFFECTIVE_START = date(2026, 6, 1)
ALPHA_CONTRACT_VALUE = 24_000_000  # INR; fixed so the QF1 penalty exposure is easy to hand-check
ALPHA_ORIGINAL = {"rate_pct": 0.5, "cap_pct": 10.0}
# Revised schedule in Alpha's amendment: weeks late -> cumulative % of contract value.
ALPHA_AMENDED_SCHEDULE = [("1", 0.5), ("2", 1.0), ("3", 2.0), ("4", 3.5), ("5 or more", 5.0)]
ALPHA_AMENDED_CAP_PCT = 5.0
FORCE_MAJEURE_NOTICE_DAYS = 5


def _long_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B %Y')}"


def _inr(amount: int) -> str:
    return f"INR {amount:,}"


def _load_projects(db_path: Path) -> list[dict[str, Any]]:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT p.project_id, p.name, p.customer_name, p.contract_id, p.project_type, m.due_date AS dispatch_date "
        "FROM projects p JOIN project_milestones m ON m.project_id = p.project_id AND m.milestone_type = 'dispatch' "
        "ORDER BY p.project_id"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _contract_terms(idx: int, project: dict[str, Any], seed: int) -> dict[str, Any]:
    """Commercial terms for the ORIGINAL agreement. Alpha's are fixed; the rest are seeded."""
    if project["project_id"] == AMENDED_PROJECT:
        value, rate, cap = ALPHA_CONTRACT_VALUE, ALPHA_ORIGINAL["rate_pct"], ALPHA_ORIGINAL["cap_pct"]
        dispatch = (date.fromisoformat(project["dispatch_date"]).toordinal() + ORIGINAL_DISPATCH_SHIFT_DAYS)
        dispatch_iso = date.fromordinal(dispatch).isoformat()
    else:
        rng = random.Random(seed * 1000 + idx)
        value = rng.randrange(8, 41) * 1_000_000
        rate, cap = rng.choice([0.5, 1.0]), rng.choice([5.0, 10.0])
        dispatch_iso = project["dispatch_date"]
    return {
        "contract_value": value, "rate_pct": rate, "cap_pct": cap, "dispatch_date": dispatch_iso,
        "effective": date.fromordinal(ORIGINAL_EFFECTIVE_START.toordinal() + 7 * idx).isoformat(),
    }


def _clauses(project: dict[str, Any], t: dict[str, Any]) -> list[tuple[str, list[tuple[str, str]]]]:
    """(section title, [(clause number, text)]) for the original agreement."""
    return [
        ("Scope and Parties", [
            ("1.1", f"This Agreement is made between Kestrel Industrial Systems (the Supplier) and "
                    f"{project['customer_name']} (the Customer) for the supply of Project {project['name']}, "
                    f"a Type {project['project_type']} industrial equipment package."),
            ("1.2", "The Supplier shall design, manufacture, test and deliver the equipment in accordance "
                    "with the technical specification annexed to this Agreement."),
        ]),
        ("Delivery Milestones", [
            ("2.1", f"Dispatch Milestone. The Supplier shall dispatch the completed equipment from its works "
                    f"on or before {_long_date(t['dispatch_date'])}."),
            ("2.2", "Dispatch is complete when the equipment has passed factory acceptance testing and been "
                    "released to the Customer's nominated carrier."),
        ]),
        ("Price", [
            ("3.1", f"The Contract Value is {_inr(t['contract_value'])}, exclusive of applicable taxes."),
        ]),
        ("Late Delivery", [
            ("4.1", f"Delay Damages. If dispatch occurs after the date in Clause 2.1, the Supplier shall pay the "
                    f"Customer damages of {t['rate_pct']:g}% of the Contract Value for each full week of delay."),
            ("4.2", f"Cap. Total damages under Clause 4.1 shall not exceed {t['cap_pct']:g}% of the Contract Value."),
            ("4.3", f"Force Majeure. Delay Damages do not accrue for a delay caused by force majeure only if the "
                    f"Supplier notifies the Customer in writing within {FORCE_MAJEURE_NOTICE_DAYS} working days of the "
                    f"event; otherwise Clause 4.1 applies in full."),
        ]),
        ("General", [
            ("5.1", "Any change to this Agreement must be in writing and signed by both parties. An amendment "
                    "supersedes the clauses it names from its effective date; all other clauses remain in force."),
            ("5.2", "This Agreement is governed by the laws of India."),
        ]),
    ]


def _header_lines(contract_id: str, document: str, version: int, effective: str, supersedes: str | None) -> list[str]:
    lines = [f"Contract No: {contract_id}", f"Document: {document}", f"Version: {version}",
             f"Effective date: {effective}"]
    if supersedes:
        lines.append(f"Supersedes: {supersedes}")
    return lines


def _write_original(project: dict[str, Any], t: dict[str, Any], path: Path) -> None:
    doc = Document()
    doc.add_heading(f"Supply Agreement - Project {project['name']}", level=0)
    for line in _header_lines(project["contract_id"], "Original Agreement", 1, t["effective"], None):
        doc.add_paragraph(line)
    for n, (title, clauses) in enumerate(_clauses(project, t), start=1):
        doc.add_heading(f"{n}. {title}", level=1)
        for number, text in clauses:
            doc.add_paragraph(f"{number} {text}")
            if number == "2.1":  # milestone table under the clause it restates (a layout the parser must handle)
                table = doc.add_table(rows=2, cols=3)
                for c, head in enumerate(["Milestone", "Date", "Clause"]):
                    table.rows[0].cells[c].text = head
                for c, val in enumerate(["Dispatch", _long_date(t["dispatch_date"]), "2.1"]):
                    table.rows[1].cells[c].text = val
    doc.save(path)


def _write_alpha_amendment(project: dict[str, Any], path: Path) -> None:
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    story: list[Any] = [Paragraph(f"Amendment No. 1 - Project {project['name']}", styles["Title"])]
    for line in _header_lines(project["contract_id"], "Amendment No. 1", 2, AMENDMENT_EFFECTIVE,
                              "Clause 2.1, Clause 4.1, Clause 4.2 of Version 1"):
        story.append(Paragraph(line, body))
    story += [
        Spacer(1, 12),
        Paragraph("1. Amended Delivery Milestone", styles["Heading2"]),
        Paragraph(f"2.1 Dispatch Milestone. The Supplier shall dispatch the completed equipment from its works "
                  f"on or before {_long_date(project['dispatch_date'])}. This replaces Clause 2.1 of Version 1.", body),
        PageBreak(),
        Paragraph("2. Amended Late Delivery Terms", styles["Heading2"]),
        Paragraph("4.1 Delay Damages. If dispatch occurs after the date in Clause 2.1, the Supplier shall pay the "
                  "Customer damages as set out in the Revised Late Delivery Schedule below. This replaces Clause 4.1 "
                  "of Version 1.", body),
        Spacer(1, 6),
    ]
    rows = [["Weeks late (full weeks)", "Damages (% of Contract Value, cumulative)"]]
    rows += [[w, f"{pct:g}%"] for w, pct in ALPHA_AMENDED_SCHEDULE]
    table = Table(rows, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story += [
        table, Spacer(1, 6),
        Paragraph(f"4.2 Cap. Total damages shall not exceed {ALPHA_AMENDED_CAP_PCT:g}% of the Contract Value. "
                  "This replaces Clause 4.2 of Version 1.", body),
        Paragraph("All other clauses of Version 1, including Clause 4.3, remain in force.", body),
    ]
    SimpleDocTemplate(str(path), pagesize=A4, invariant=1).build(story)


def generate(db_path: Path, out_dir: Path, truth_path: Path, seed: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    projects = _load_projects(db_path)
    documents = []
    alpha_terms: dict[str, Any] = {}

    for idx, project in enumerate(projects):
        t = _contract_terms(idx, project, seed)
        _write_original(project, t, out_dir / f"{project['contract_id']}_v1.docx")
        documents.append({"file": f"{project['contract_id']}_v1.docx", "version": 1, "effective": t["effective"]})
        if project["project_id"] == AMENDED_PROJECT:
            _write_alpha_amendment(project, out_dir / f"{project['contract_id']}_v2_amendment1.pdf")
            documents.append({"file": f"{project['contract_id']}_v2_amendment1.pdf", "version": 2,
                              "effective": AMENDMENT_EFFECTIVE})
            alpha_terms = t

    more_documents, more_defects = generate_more(db_path, out_dir)  # supplier agreements, specs, SOP, notices (D36)
    documents += more_documents
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({
        "note": "Planted defects for the documents only (DR-G7). Not the full DR-G4 truth schema.",
        "documents": documents,
        "defects": more_defects + [
            {
                "id": "DOC-001", "type": "amendment_supersedes_clause", "ch_tag": "CH8",
                "location": f"CTR-{AMENDED_PROJECT}: Version 2 (amendment, effective {AMENDMENT_EFFECTIVE}) over Version 1",
                "description": "Amendment supersedes clauses 2.1, 4.1 and 4.2. Governing values: dispatch "
                               f"{projects[0]['dispatch_date']}, cap {ALPHA_AMENDED_CAP_PCT:g}%, schedule table. "
                               f"Original (superseded): dispatch {alpha_terms['dispatch_date']}, "
                               f"{alpha_terms['rate_pct']:g}%/week, cap {alpha_terms['cap_pct']:g}%.",
                "governing": {"dispatch_date": projects[0]["dispatch_date"], "cap_pct": ALPHA_AMENDED_CAP_PCT,
                              "schedule_pct": {w: pct for w, pct in ALPHA_AMENDED_SCHEDULE},
                              "contract_value": alpha_terms["contract_value"]},
                "superseded": {"dispatch_date": alpha_terms["dispatch_date"], "rate_pct_per_week": alpha_terms["rate_pct"],
                               "cap_pct": alpha_terms["cap_pct"]},
            },
            {
                "id": "DOC-002", "type": "conditional_clause", "ch_tag": "CH8",
                "location": "clause 4.3 of every contract",
                "description": f"Force majeure relief applies only if notified within {FORCE_MAJEURE_NOTICE_DAYS} working days.",
            },
            {
                "id": "DOC-003", "type": "table_in_pdf", "ch_tag": "CH5",
                "location": f"CTR-{AMENDED_PROJECT}_v2_amendment1.pdf page 2",
                "description": "Governing penalty schedule is a table, not prose.",
            },
        ],
    }, indent=2))
    print(f"Wrote {len(documents)} documents to {out_dir}")
    print(f"Wrote {truth_path} ({3 + len(more_defects)} planted defects logged)")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--truth", type=Path, default=DEFAULT_TRUTH)
    args = parser.parse_args()

    seed = int(yaml.safe_load(args.config.read_text())["seed"])
    generate(args.db, args.out_dir, args.truth, seed)


if __name__ == "__main__":
    main()
