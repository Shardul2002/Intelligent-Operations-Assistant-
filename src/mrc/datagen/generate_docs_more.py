"""The rest of the document source, deliberately small (project.md D36): supplier agreements, an approved supplier list, material
specifications with approved substitutes, an expedite-approval procedure and quality hold notices. With the customer contracts
from generate_docs.py that is 24 files.

Same shape as the contracts, so doc_store reads them all the same way: a header block (Document No, Document, Version,
Effective date, Supersedes), numbered sections and clauses, DOCX for the originals, PDF for amendments and notices. Facts that
exist in the ERP (supplier names and lead times, approved suppliers, material names) are read from it, and the emails and chat
quote some of the same numbers, so the documents agree with them except where a defect is planted on purpose:

  - DOC-004 (CH8): AGR-SUP-1004 (cable glands) has an amendment effective 2026-10-01 that lowers the minimum order quantity from
    500 to 200. The supplier's mail of 17 Oct still quotes 500 (EML-T010): the governing figure is 200.
  - DOC-005 (CH2): AGR-SUP-1007 sets the expedite fee at INR 8,000; the supplier's own mail quotes INR 8,500 (EML-T015).
  - DOC-006 (CH2): the approved supplier list marks SUP-1007 as lapsed for MAT-0222 (re-audit pending); the ERP still says approved.
  - DOC-007 (CH1, CH8): the cable-gland, aluminium-sheet, MS-plate and fastener specifications list approved substitutes, some
    unconditional, some conditional, one not approved at all.
  - DOC-008 (CH7): quality hold notices are versioned. QHN-0001 puts 250 pcs on hold (v1, 14 Oct) and releases all but 40 (v2, 17 Oct),
    as the chat says (CHT-001) while the ERP shows no hold; QHN-0002 holds about 40% of a gasket lot (v1) and releases it (v2).
  - DOC-009 (CH8): the expedite procedure sets who approves which fee band; the INR 12,000 fee in the chat and mail needs the
    Operations Head, in writing, before the supplier's deadline.
  Everything else confirms the ERP, so the existing scenario cards are unchanged.

Usage: called by generate_docs.generate (python -m mrc.datagen.generate_docs).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from mrc.datagen.generate_chat import HOLD_AFTER_QTY, HOLD_FIRST_QTY, SHARED_MATERIAL
from mrc.datagen.generate_emails import EXPEDITE_FEE_INR, HOLD_SHARE

BUYER = "Kestrel Industrial Systems"
AGREEMENT_EFFECTIVE = "2026-03-02"
SPEC_EFFECTIVE = "2026-03-01"
LIST_EFFECTIVE = "2026-10-02"
SOP_EFFECTIVE = "2026-05-01"
MOQ_AMENDMENT = ("SUP-1004", 500, 200, "2026-10-01")  # supplier, original MOQ, amended MOQ, effective date
LAPSED = ("MAT-0222", "SUP-1007", "2026-09-30")       # material, supplier, date the approval lapsed
EXPEDITE_MAIL_FEE = {"SUP-1007": 8_500}                 # what the supplier's mail says, against the agreement's figure

# per supplier: minimum order quantity (units per order line), expedite fee (INR per order line), max days pulled in,
# quotation validity (days), payment terms (days). The fee for SUP-1005 is the one the chat and mail discuss.
TERMS = {
    "SUP-1000": (100, 15_000, 3, 30, 45), "SUP-1001": (50, 7_500, 3, 30, 45), "SUP-1002": (500, 9_000, 4, 30, 60),
    "SUP-1003": (300, 10_000, 3, 45, 45), "SUP-1004": (MOQ_AMENDMENT[1], 12_500, 3, 30, 45),
    "SUP-1005": (250, EXPEDITE_FEE_INR, 3, 30, 45), "SUP-1006": (400, 6_000, 2, 30, 30), "SUP-1007": (250, 8_000, 5, 20, 45),
}
# which substitutes each specification lists: material -> [(substitute, status, condition)]
SUBSTITUTES = {
    "MAT-0204": [("MAT-0214", "approved", None), ("MAT-0224", "conditional", "only with the sealing washer part fitted")],
    "MAT-0205": [("MAT-0215", "conditional", "only with the Customer's written approval on Type C projects")],
    "MAT-0211": [("MAT-0201", "conditional", "only with a mill test certificate for the lot"),
                 ("MAT-0221", "not approved", "its thickness tolerance is outside the drawing limit")],
    SHARED_MATERIAL: [("MAT-0202", "approved", None), ("MAT-0212", "approved", None)],
}
LIST_MATERIALS = [f"MAT-02{n:02d}" for n in range(0, 8)] + ["MAT-0211", "MAT-0214", "MAT-0215", SHARED_MATERIAL]
FEE_BANDS = [(10_000, "Planning Manager"), (50_000, "Operations Head"), (None, "Operations Head and Finance Director")]


def _long(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B %Y')}"


def _header(doc_no: str, document: str, version: int, effective: str, supersedes: str | None = None) -> list[str]:
    lines = [f"Document No: {doc_no}", f"Document: {document}", f"Version: {version}", f"Effective date: {effective}"]
    return lines + ([f"Supersedes: {supersedes}"] if supersedes else [])


Section = tuple[str, list[tuple[str, str]]]


def _docx(path: Path, title: str, header: list[str], sections: list[Section], tables: dict[str, list[list[str]]] | None = None) -> None:
    doc = Document()
    doc.add_heading(title, level=0)
    for line in header:
        doc.add_paragraph(line)
    for n, (heading, clauses) in enumerate(sections, start=1):
        doc.add_heading(f"{n}. {heading}", level=1)
        for number, text in clauses:
            doc.add_paragraph(f"{number} {text}")
            if tables and number in tables:  # a table under the clause that introduces it
                rows = tables[number]
                table = doc.add_table(rows=len(rows), cols=len(rows[0]))
                for r, row in enumerate(rows):
                    for c, val in enumerate(row):
                        table.rows[r].cells[c].text = val
    doc.save(path)


def _pdf(path: Path, title: str, header: list[str], sections: list[Section], closing: str | None = None) -> None:
    styles = getSampleStyleSheet()
    story: list[Any] = [Paragraph(title, styles["Title"])] + [Paragraph(h, styles["BodyText"]) for h in header] + [Spacer(1, 10)]
    for n, (heading, clauses) in enumerate(sections, start=1):
        story.append(Paragraph(f"{n}. {heading}", styles["Heading2"]))
        story += [Paragraph(f"{number} {text}", styles["BodyText"]) for number, text in clauses]
    if closing:
        story.append(Paragraph(closing, styles["BodyText"]))
    SimpleDocTemplate(str(path), pagesize=A4, invariant=1).build(story)


class World:
    def __init__(self, db_path: Path) -> None:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        self.suppliers = [dict(r) for r in conn.execute("SELECT supplier_id, name, default_lead_time_days FROM suppliers ORDER BY supplier_id")]
        self.material = {r["material_id"]: r["name"] for r in conn.execute("SELECT material_id, name FROM materials")}
        self.approved: dict[str, list[tuple[str, str]]] = {}
        for r in conn.execute("SELECT material_id, supplier_id, approved_since FROM material_approved_suppliers WHERE is_approved=1 "
                              "ORDER BY material_id, supplier_id"):
            self.approved.setdefault(r["material_id"], []).append((r["supplier_id"], r["approved_since"]))
        self.po_line = {r["po_line_id"]: dict(r) for r in conn.execute(
            "SELECT l.po_line_id, l.material_id, l.qty_ordered, l.uom, l.promised_date FROM po_lines l")}
        self.stock_store_a = {r["material_id"]: dict(r) for r in conn.execute("SELECT * FROM stock WHERE store_id='STORE-A'")}
        conn.close()


def _agreements(w: World, out: Path, docs: list[dict[str, Any]]) -> None:
    for s in w.suppliers:
        moq, fee, days, valid, pay = TERMS.get(s["supplier_id"], (100, 10_000, 3, 30, 45))
        sections: list[Section] = [
            ("Scope and Parties", [("1.1", f"This Agreement is made between {BUYER} (the Buyer) and {s['name']} (the Supplier) for the "
                                           "supply of materials under purchase orders issued by the Buyer.")]),
            ("Order Terms", [
                ("2.1", f"Minimum Order Quantity. The Supplier accepts orders of not less than {moq} units per order line."),
                ("2.2", f"Lead Time. The standard lead time is {s['default_lead_time_days']} days from the date of the purchase order.")]),
            ("Expedite", [
                ("3.1", f"Expedite. At the Buyer's written request the Supplier shall deliver up to {days} working days earlier than the "
                        f"promised date, for a fee of INR {fee:,} per order line."),
                ("3.2", "Conditions. The fee is payable only if the Supplier delivers by the pulled-in date and the Buyer approved the fee in "
                        "writing before the deadline stated by the Supplier; otherwise the original date applies and no fee is due.")]),
            ("Price and Payment", [
                ("4.1", f"Quoted prices are valid for {valid} days from the quotation date."),
                ("4.2", f"Payment is due {pay} days from the date of the invoice.")]),
            ("General", [
                ("5.1", "Any change to this Agreement must be in writing and signed by both parties. An amendment supersedes the clauses it "
                        "names from its effective date; all other clauses remain in force."),
                ("5.2", "This Agreement is governed by the laws of India.")]),
        ]
        doc_no = f"AGR-{s['supplier_id']}"
        _docx(out / f"{doc_no}_v1.docx", f"Supply Agreement - {s['name']}", _header(doc_no, "Original Agreement", 1, AGREEMENT_EFFECTIVE), sections)
        docs.append({"file": f"{doc_no}_v1.docx", "version": 1, "effective": AGREEMENT_EFFECTIVE})
        if s["supplier_id"] == MOQ_AMENDMENT[0]:
            _pdf(out / f"{doc_no}_v2_amendment1.pdf", f"Amendment No. 1 - {s['name']}",
                 _header(doc_no, "Amendment No. 1", 2, MOQ_AMENDMENT[3], "Clause 2.1 of Version 1"),
                 [("Amended Order Terms", [("2.1", f"Minimum Order Quantity. The Supplier accepts orders of not less than {MOQ_AMENDMENT[2]} "
                                                   "units per order line. This replaces Clause 2.1 of Version 1.")])],
                 "All other clauses of Version 1 remain in force.")
            docs.append({"file": f"{doc_no}_v2_amendment1.pdf", "version": 2, "effective": MOQ_AMENDMENT[3]})


def _approved_list(w: World, out: Path, docs: list[dict[str, Any]]) -> None:
    clauses = []
    for i, mat in enumerate(LIST_MATERIALS, start=1):
        entries = []
        for sup, since in w.approved.get(mat, []):
            if (mat, sup) == LAPSED[:2]:
                entries.append(f"{sup} (approval lapsed {LAPSED[2]}, re-audit pending)")
            else:
                entries.append(f"{sup} (approved since {since})")
        clauses.append((f"2.{i}", f"{mat} {w.material[mat]}: " + "; ".join(entries) + "."))
    sections: list[Section] = [("Purpose", [("1.1", "This list names the suppliers the Buyer may order each material from. A supplier whose approval has "
                                                  "lapsed may not receive new orders until it passes a re-audit.")]), ("Materials", clauses)]
    _docx(out / "ASL-0001_v1.docx", "Approved Supplier List", _header("ASL-0001", "Approved Supplier List", 1, LIST_EFFECTIVE), sections)
    docs.append({"file": "ASL-0001_v1.docx", "version": 1, "effective": LIST_EFFECTIVE})


def _specs(w: World, out: Path, docs: list[dict[str, Any]]) -> None:
    for mat, subs in SUBSTITUTES.items():
        lines = []
        for i, (sub, status, cond) in enumerate(subs, start=1):
            if status == "approved":
                text = f"{sub} {w.material[sub]}: approved substitute, no restriction."
            elif status == "conditional":
                text = f"{sub} {w.material[sub]}: approved substitute {cond}."
            else:
                text = f"{sub} {w.material[sub]}: NOT an approved substitute, {cond}."
            lines.append((f"3.{i}", text))
        sections: list[Section] = [
            ("Identification", [("1.1", f"{mat} {w.material[mat]}, the item this specification covers.")]),
            ("Requirements", [("2.1", "The item shall conform to the drawing and the applicable standard, with the tolerances stated on the drawing.")]),
            ("Approved Substitutes", lines),
        ]
        doc_no = f"SPEC-{mat}"
        _docx(out / f"{doc_no}_v1.docx", f"Material Specification - {w.material[mat]}", _header(doc_no, "Material Specification", 1, SPEC_EFFECTIVE), sections)
        docs.append({"file": f"{doc_no}_v1.docx", "version": 1, "effective": SPEC_EFFECTIVE})


def _procedure(out: Path, docs: list[dict[str, Any]]) -> None:
    sections: list[Section] = [
        ("Purpose", [("1.1", "This procedure sets who may approve a supplier expedite fee and by when.")]),
        ("Approval Authority", [
            ("2.1", "Approval Bands. The fee for an expedite is approved by the role in the table below, according to its amount."),
            ("2.2", "Timing. Approval must be given in writing before the deadline stated by the supplier. A fee approved after that deadline "
                    "is not valid unless the supplier agrees in writing.")]),
        ("Records", [("3.1", "The approver's name and the date of approval are recorded in the expedite log.")]),
    ]
    rows = [["Fee band", "Approver"], ["Up to INR 10,000", FEE_BANDS[0][1]], ["INR 10,001 to INR 50,000", FEE_BANDS[1][1]],
            ["Above INR 50,000", FEE_BANDS[2][1]]]
    _docx(out / "SOP-EXP-001_v1.docx", "Procedure - Expedite Approval", _header("SOP-EXP-001", "Standard Operating Procedure", 1, SOP_EFFECTIVE),
          sections, {"2.1": rows})
    docs.append({"file": "SOP-EXP-001_v1.docx", "version": 1, "effective": SOP_EFFECTIVE})


def _notices(w: World, out: Path, docs: list[dict[str, Any]]) -> None:
    mat = SHARED_MATERIAL
    n1 = [("QHN-0001", 1, "2026-10-14", f"Quality hold. {HOLD_FIRST_QTY} pcs of {mat} {w.material[mat]} at STORE-A are on hold after incoming inspection "
                                       "found rust marks on box 3. The stock may not be issued until quality releases it.", None),
          ("QHN-0001", 2, "2026-10-17", f"Release. After retest, all of the held stock at STORE-A is released except {HOLD_AFTER_QTY} pcs (box 3), which stay on hold. "
                                       "This replaces the quantity in Version 1.", "Clause 1.1 of Version 1")]
    line = w.po_line["PO-4006-1"]
    held = round(line["qty_ordered"] * HOLD_SHARE)
    n2 = [("QHN-0002", 1, "2026-10-14", f"Quality hold. About {held} pcs ({HOLD_SHARE:.0%}) of the lot on purchase order PO-4006, batch GG-4471, failed incoming inspection "
                                       "at the Supplier and are on hold pending retest. The remainder ships as planned.", None),
          ("QHN-0002", 2, "2026-10-18", "Release. The retest passed. The whole lot on PO-4006 is released for delivery on the promised date. "
                                       "This replaces Version 1.", "Clause 1.1 of Version 1")]
    for doc_no, version, effective, text, supersedes in n1 + n2:
        name = "Quality Hold Notice" if version == 1 else "Quality Hold Release"
        _pdf(out / f"{doc_no}_v{version}.pdf", name, _header(doc_no, name, version, effective, supersedes), [("Notice", [("1.1", text)])])
        docs.append({"file": f"{doc_no}_v{version}.pdf", "version": version, "effective": effective})


def generate_more(db_path: Path, out_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Write the files; return (the documents written, the planted items for the truth file)."""
    w, docs = World(db_path), []
    _agreements(w, out_dir, docs)
    _approved_list(w, out_dir, docs)
    _specs(w, out_dir, docs)
    _procedure(out_dir, docs)
    _notices(w, out_dir, docs)
    fee_mail = next(iter(EXPEDITE_MAIL_FEE.items()))
    defects = [
        {"id": "DOC-004", "type": "amendment_supersedes_clause", "ch_tag": "CH8", "document": f"AGR-{MOQ_AMENDMENT[0]}",
         "description": f"Version 2 (effective {MOQ_AMENDMENT[3]}) lowers the minimum order quantity from {MOQ_AMENDMENT[1]} to {MOQ_AMENDMENT[2]}; the "
                        "supplier's mail of 17 Oct still says 500.", "governing_moq": MOQ_AMENDMENT[2], "superseded_moq": MOQ_AMENDMENT[1]},
        {"id": "DOC-005", "type": "term_differs_from_mail", "ch_tag": "CH2", "document": f"AGR-{fee_mail[0]}",
         "description": f"The agreement's expedite fee is INR {TERMS[fee_mail[0]][1]:,}; the supplier's mail quotes INR {fee_mail[1]:,}.",
         "agreement_fee_inr": TERMS[fee_mail[0]][1], "mail_fee_inr": fee_mail[1]},
        {"id": "DOC-006", "type": "approval_lapsed_in_list_not_in_erp", "ch_tag": "CH2", "document": "ASL-0001",
         "description": f"{LAPSED[1]} is marked lapsed for {LAPSED[0]} (since {LAPSED[2]}); the ERP still lists it approved.",
         "material_id": LAPSED[0], "supplier_id": LAPSED[1]},
        {"id": "DOC-007", "type": "approved_substitutes", "ch_tag": "CH1", "document": "SPEC-*",
         "description": "Specifications list substitutes: " + "; ".join(f"{m}: " + ", ".join(f"{s} ({st})" for s, st, _ in v) for m, v in SUBSTITUTES.items()) + ".",
         "substitutes": {m: [{"material_id": s, "status": st, "condition": c} for s, st, c in v] for m, v in SUBSTITUTES.items()}},
        {"id": "DOC-008", "type": "versioned_hold_notice", "ch_tag": "CH7", "document": "QHN-0001, QHN-0002",
         "description": f"QHN-0001: {HOLD_FIRST_QTY} pcs on hold (v1), released except {HOLD_AFTER_QTY} (v2, governing); the ERP shows none. "
                        "QHN-0002: a gasket lot on hold (v1), released (v2, governing)."},
        {"id": "DOC-009", "type": "approval_authority", "ch_tag": "CH8", "document": "SOP-EXP-001",
         "description": f"A fee of INR {EXPEDITE_FEE_INR:,} falls in the INR 10,001 to INR 50,000 band: the Operations Head approves, in writing, "
                        "before the supplier's deadline."},
    ]
    return docs, defects
