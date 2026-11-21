"""Seeded generator for supplier correspondence (DR-G1, DR-G2, DR-G7; CH7, CH3, CH1; project.md D33).

15 threads, about 42 messages, one JSON file per thread in data/emails/. Each PO line's facts (supplier, material, quantity,
promised date, what was already received) are read from the ERP database, so the emails agree with SQL except where a
defect is planted on purpose. Dates are written the way people write them in mail ("Mon 3 Nov", "03/11", "w/c 24 Nov",
"3rd Nov", "by Friday"), never ISO, and quoted earlier mail is kept inside replies.

Planted items (logged to data/truth/email_defects.json for src/mrc/eval/ only):
  - EML-001 (CH7, CH3): PO-4001-1. The ERP says 10 Nov (revised once, 17 Oct). The supplier first hedges ("tentatively"),
    confirms 10 Nov, then on 18 Oct corrects it to 24 Nov (firm), a day after the ERP was updated: the ERP is stale and the
    latest firm claim is 24 Nov. The last reply quotes the old 10 Nov in a "> " block, which is not a new promise.
  - EML-002 (CH7): PO-4003-1. ERP 27 Nov. A hedged "should reach you by 27 Nov hopefully", a vague "w/c 24 Nov", then a firm
    correction: 3 Dec.
  - EML-003 (CH7): PO-4005-1. ERP 4 Nov. The supplier OFFERS to pull in to 2 Nov if an expedite fee (INR 12,000) is approved
    by Wed 22 Oct. A conditional offer is not a promise; the date stays 4 Nov.
  - EML-004 (CH7): PO-4006-1. A quality hold notice (about 40% of the lot failed incoming inspection), then a later message
    that the re-test passed and the whole PO releases on the ERP date: the latest message cancels the hold.
  - EML-005 (CH11 in the ERP): PO-4000. The supplier states there is ONE order of 396 kg; the second line (681 kg) is a
    duplicate entry on our side.
  - EML-006 (CH1): senders appear under aliases and abbreviations ("L&T Elec", "Precision Comp", "KAV8", "PO4001").
  - Quotes with terms for later actions: MOQ, lead time, validity, expedite fee (PO-4004 reorder, PO-4007).
  Everything else confirms the ERP (balances, dates), so the existing scenario cards that rest on those lines still hold.

Usage:
    python -m mrc.datagen.generate_emails --config configs/world.yaml
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO_ROOT / "configs/world.yaml"
DEFAULT_DB = REPO_ROOT / "data/erp_database.db"
DEFAULT_OUT_DIR = REPO_ROOT / "data/emails"
DEFAULT_TRUTH = REPO_ROOT / "data/truth/email_defects.json"

US_NAME, US_ADDR = "Kestrel Procurement", "procurement@kestrel-industrial.example"
EXPEDITE_FEE_INR = 12_000
EXPEDITE_PULL_IN_DAYS = 2   # PO-4005-1: offered delivery is this many days before the promised date
LATE_SLIP_DAYS = 14         # PO-4001-1: the corrected date is this many days after the ERP date
PO3_SLIP_DAYS = 6           # PO-4003-1: the corrected date is this many days after the ERP date
HOLD_SHARE = 0.4            # PO-4006-1: share of the lot on hold in the quality notice


# ---- how people write dates ---------------------------------------------------------------------

def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def long_(d: date) -> str:
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def short(d: date) -> str:
    return f"{d.day} {d.strftime('%b')}"


def ordinal(d: date) -> str:
    return f"{_ord(d.day)} {d.strftime('%b')}"


def slash(d: date) -> str:
    return f"{d.day:02d}/{d.month:02d}"


def wc(d: date) -> str:
    return f"w/c {d.day} {d.strftime('%b')}"


# ---- the world ----------------------------------------------------------------------------------

class Line:
    """One PO line with what the ERP knows about it and the names it goes by."""

    def __init__(self, row: sqlite3.Row, received: float) -> None:
        self.po_id, self.po_line_id, self.supplier_id = row["po_id"], row["po_line_id"], row["supplier_id"]
        self.supplier, self.aliases = row["supplier"], json.loads(row["alias_names"] or "[]")
        self.material_id, self.material = row["material_id"], row["material"]
        self.qty, self.uom, self.unit_price = row["qty_ordered"], row["uom"], row["unit_price"]
        self.promised = date.fromisoformat(row["promised_date"])
        self.received = round(received, 1)
        self.balance = round(self.qty - self.received, 1)
        self.po_num = self.po_id.split("-")[1]  # "4001"

    def name(self, i: int = 0) -> str:
        """The supplier's name as it appears in a mail: the official name or one of its aliases."""
        names = [self.supplier, *self.aliases]
        return names[i % len(names)]

    def addr(self) -> str:
        slug = "".join(c for c in self.supplier.lower() if c.isalnum())[:14]
        return f"orders@{slug}.example"


def _lines(db_path: Path) -> dict[str, Line]:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT p.po_id, p.supplier_id, s.name AS supplier, s.alias_names, l.po_line_id, l.material_id, m.name AS material, "
        "l.qty_ordered, l.uom, l.unit_price, l.promised_date FROM purchase_orders p JOIN suppliers s ON s.supplier_id=p.supplier_id "
        "JOIN po_lines l ON l.po_id=p.po_id AND l.po_line_id NOT LIKE '%-DUP' JOIN materials m ON m.material_id=l.material_id "
        "ORDER BY p.po_id").fetchall()
    out = {}
    for r in rows:
        got = conn.execute("SELECT COALESCE(SUM(qty_received),0) FROM goods_receipts WHERE po_line_id=?", (r["po_line_id"],)).fetchone()[0]
        out[r["po_id"]] = Line(r, got)
    conn.close()
    return out


class Builder:
    def __init__(self, as_of: date, rng: random.Random) -> None:
        self.as_of, self.rng = as_of, rng
        self.threads: list[dict[str, Any]] = []

    def thread(self, subject: str, line: Line) -> "Thread":
        t = Thread(self, f"EML-T{len(self.threads) + 1:03d}", subject, line)
        self.threads.append(t.data)
        return t


class Thread:
    def __init__(self, b: Builder, thread_id: str, subject: str, line: Line) -> None:
        self.b, self.line = b, line
        self.last: datetime | None = None  # a reply is never sent before the message before it
        self.data: dict[str, Any] = {"thread_id": thread_id, "subject": subject, "messages": []}

    def say(self, days_before: int, who: str, body: str, *, supplier_name: str | None = None, hour: int | None = None,
            subject: str | None = None) -> "Thread":
        """One message. who is 'us' or 'them'; days_before counts back from as_of (0 = the as-of day)."""
        n = len(self.data["messages"]) + 1
        sent = datetime.combine(self.b.as_of - timedelta(days=days_before), datetime.min.time()) + timedelta(
            hours=hour if hour is not None else self.b.rng.randint(8, 17), minutes=self.b.rng.randint(0, 59))
        if self.last is not None and sent <= self.last:
            sent = self.last + timedelta(minutes=self.b.rng.randint(5, 90))
        self.last = sent
        them = (supplier_name or self.line.name(), self.line.addr())
        sender, receiver = ((US_NAME, US_ADDR), them) if who == "us" else (them, (US_NAME, US_ADDR))
        prefix = "" if n == 1 else "RE: "
        self.data["messages"].append({
            "message_id": f"{self.data['thread_id']}-M{n}", "sent_at": sent.isoformat(timespec="minutes"),
            "direction": "outbound" if who == "us" else "inbound",
            "from_name": sender[0], "from_addr": sender[1], "to_name": receiver[0], "to_addr": receiver[1],
            "subject": subject or prefix + self.data["subject"], "body": body.strip(),
        })
        return self


def _build(lines: dict[str, Line], as_of: date, rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    b, defects = Builder(as_of, rng), []

    # PO-4000: confirmation, then the duplicate-line clarification (EML-005)
    p = lines["PO-4000"]
    b.thread(f"PO {p.po_num} - {p.material}: delivery date", p) \
        .say(5, "us", f"Hello,\nPlease confirm the delivery date for the balance of PO {p.po_num} ({p.material}).\nRegards,\nProcurement") \
        .say(4, "them", f"Confirming PO-{p.po_num} line 1: balance {p.balance} {p.uom} will be delivered by {long_(p.promised)}. "
                        f"{p.received} {p.uom} was delivered to STORE-A on {short(as_of - timedelta(days=5))}.\nRegards,\n{p.name(1)}") \
        .say(3, "us", "Thanks, noted.")
    b.thread(f"PO {p.po_num} duplicate line?", p) \
        .say(3, "us", f"Our system shows two lines on PO {p.po_num} for {p.material}: {p.qty} {p.uom} and a second one for a "
                      f"larger quantity. Is the second a separate order?") \
        .say(2, "them", f"Only ONE order, {p.qty} {p.uom}. The second line is a duplicate entry on your side - we have no such "
                        f"order. Please cancel it.\n{p.name(0)}", supplier_name=p.name(0)) \
        .say(2, "us", "Understood, we will have the duplicate removed.")
    defects.append({"id": "EML-005", "type": "duplicate_confirmed_by_supplier", "ch_tag": "CH11", "thread": "EML-T002",
                    "description": f"{p.name(0)} confirms one order of {p.qty} {p.uom} on {p.po_id}; the second ERP line is a duplicate."})

    # PO-4001: the slip, the earlier chase, and the quoted old date (EML-001, EML-006)
    p = lines["PO-4001"]
    old, new = p.promised, p.promised + timedelta(days=LATE_SLIP_DAYS)
    b.thread(f"PO{p.po_num} {p.material} - ETA", p) \
        .say(8, "us", f"Hi,\nPO {p.po_num} - {p.material}: the ERP shows promised delivery {short(old - timedelta(days=10))}. Please confirm.") \
        .say(7, "them", f"Checking with the plant, will revert by Friday.", supplier_name=p.name(1)) \
        .say(6, "us", "Any update on this? We have a customer waiting.")
    b.thread(f"PO{p.po_num} {p.material} - ETA update", p) \
        .say(5, "them", f"Hello,\nPO{p.po_num}: ETA is slipping because of a raw material delay. We are now looking at tentatively "
                        f"{short(old)}, will confirm.\n{p.name(1)}", supplier_name=p.name(1)) \
        .say(2, "them", f"Confirmed: dispatch from our works {short(old)}, delivery the same week.\n{p.name(1)}", supplier_name=p.name(1)) \
        .say(2, "us", "Thanks for confirming.")
    quoted = (f"> Confirmed: dispatch from our works {short(old)}, delivery the same week.\n"
              f"> {p.name(1)}")
    b.thread(f"RE: PO{p.po_num} {p.material} - revised dispatch", p) \
        .say(1, "them", f"Apologies - truck allocation issue. Please disregard our mail of {short(as_of - timedelta(days=2))}. "
                        f"Revised dispatch is {long_(new)}. We cannot do earlier.\n{p.name(1)}", supplier_name=p.name(1), hour=16) \
        .say(0, "us", f"That is {LATE_SLIP_DAYS} days later than agreed. Can you expedite?", hour=8) \
        .say(0, "them", f"No, {short(new)} is final.\n\n{quoted}", supplier_name=p.name(1), hour=10)
    defects.append({"id": "EML-001", "type": "later_firm_correction", "ch_tag": "CH7", "thread": "EML-T005",
                    "description": f"{p.po_line_id}: ERP promised {old.isoformat()}; the supplier's latest firm statement "
                                   f"(sent {(as_of - timedelta(days=1)).isoformat()}, reconfirmed {as_of.isoformat()}) is dispatch "
                                   f"{new.isoformat()}. The old date is quoted in the last reply and is not a new promise.",
                    "erp_promised_date": old.isoformat(), "latest_firm_date": new.isoformat()})
    defects.append({"id": "EML-006", "type": "supplier_alias_and_abbreviation", "ch_tag": "CH1", "thread": "EML-T003",
                    "description": "Senders appear under aliases ('" + p.name(1) + "', 'Precision Comp', 'KAV8') and POs as 'PO4001'."})

    # PO-4002: balance confirmation, abbreviations
    p = lines["PO-4002"]
    b.thread(f"PO {p.po_num} - {p.material} bal", p) \
        .say(2, "them", f"PO {p.po_num} bal {p.balance} {p.uom} (ordered {p.qty}, {p.received} delivered {short(as_of - timedelta(days=3))}): "
                        f"dispatching {short(p.promised - timedelta(days=2))}, with you by {short(p.promised)}.") \
        .say(2, "us", "Noted, thanks.") \
        .say(1, "them", "Invoice follows. Pls ignore our earlier quote for M10 (price valid till 15 Oct).")

    # PO-4003: hedged promise, vague week, firm correction (EML-002)
    p = lines["PO-4003"]
    late = p.promised + timedelta(days=PO3_SLIP_DAYS)
    b.thread(f"P.O. {p.po_num} {p.material}", p) \
        .say(4, "them", f"PO {p.po_num} {p.material}: balance {p.balance} {p.uom}. Should reach you by {short(p.promised)} hopefully, "
                        f"will confirm once the truck is booked.", supplier_name=p.name(1)) \
        .say(3, "us", "Please confirm a firm date asap.") \
        .say(3, "them", f"Will do, tentatively {wc(p.promised - timedelta(days=3))}.", supplier_name=p.name(1))
    b.thread(f"RE: P.O. {p.po_num} {p.material} - correction", p) \
        .say(1, "them", f"Correction to my earlier mails: the truck cannot be booked before {short(late - timedelta(days=2))}. "
                        f"Firm delivery {ordinal(late)}.", supplier_name=p.name(1)) \
        .say(0, "us", f"Understood, thanks for confirming {short(late)}.")
    defects.append({"id": "EML-002", "type": "hedged_then_corrected", "ch_tag": "CH7", "thread": "EML-T008",
                    "description": f"{p.po_line_id}: ERP promised {p.promised.isoformat()}; the supplier hedged, then firmly "
                                   f"corrected to {late.isoformat()}.", "erp_promised_date": p.promised.isoformat(),
                    "latest_firm_date": late.isoformat()})

    # PO-4004: confirmation, and a reorder quote with terms
    p = lines["PO-4004"]
    b.thread(f"PO {p.po_num} - {p.material}: delivery date", p) \
        .say(6, "us", f"Please confirm the delivery date for PO {p.po_num}.") \
        .say(5, "them", f"Confirm {long_(p.promised)}, {p.qty} {p.uom}.") \
        .say(5, "us", "Thanks.")
    b.thread(f"{p.material} - extra quantity quote", p) \
        .say(3, "us", f"We need 200 more {p.material} urgently. Can you supply quickly?") \
        .say(2, "them", f"MOQ for this item is 500 {p.uom}. Lead time 21 days from order. Price {round(p.unit_price * 1.08, 2)} per "
                        f"{p.uom}, valid till {short(as_of + timedelta(days=12))}.") \
        .say(2, "us", "Will revert.")

    # PO-4005: the conditional expedite offer (EML-003)
    p = lines["PO-4005"]
    offer, deadline = p.promised - timedelta(days=EXPEDITE_PULL_IN_DAYS), as_of + timedelta(days=3)
    b.thread(f"PO {p.po_num} {p.material} - earlier delivery?", p) \
        .say(4, "us", f"Can you deliver PO {p.po_num} earlier than {short(p.promised)}? We need it for a dispatch on {short(p.promised - timedelta(days=1))}.") \
        .say(3, "them", f"We could pull in to {short(offer)} if you approve expedite - fee INR {EXPEDITE_FEE_INR:,} - and confirm by "
                        f"{long_(deadline)}. Otherwise {short(p.promised)} stands.", supplier_name=p.name(1)) \
        .say(2, "us", "Checking internally, will revert.")
    b.thread(f"RE: PO {p.po_num} {p.material} - expedite offer", p) \
        .say(1, "them", f"Reminder: the expedite offer lapses {long_(deadline)}. Standard delivery {short(p.promised)} unchanged.", supplier_name=p.name(1)) \
        .say(1, "us", "Standard stays for now.")
    defects.append({"id": "EML-003", "type": "conditional_offer_not_a_promise", "ch_tag": "CH7", "thread": "EML-T011",
                    "description": f"{p.po_line_id}: the supplier offers {offer.isoformat()} only if INR {EXPEDITE_FEE_INR:,} is approved by "
                                   f"{deadline.isoformat()}; no approval was given, so the date stays {p.promised.isoformat()}.",
                    "erp_promised_date": p.promised.isoformat(), "offered_date": offer.isoformat(), "expedite_fee_inr": EXPEDITE_FEE_INR})

    # PO-4006: quality hold, then the re-test passes (EML-004)
    p = lines["PO-4006"]
    held = round(p.qty * HOLD_SHARE)
    b.thread(f"PO {p.po_num} {p.material} - quality hold", p) \
        .say(5, "them", f"Quality hold: batch GG-4471 failed incoming inspection at our end. About {int(HOLD_SHARE * 100)}% of PO {p.po_num} "
                        f"(approx {held} {p.uom}) is on hold pending re-test. The rest ships as planned for {short(p.promised)}.") \
        .say(4, "us", "When will the rest arrive?") \
        .say(3, "them", f"Re-test result due {short(as_of + timedelta(days=5))}, then we will advise. Replacement lot ETA "
                        f"{short(p.promised + timedelta(days=7))} if rejected.")
    b.thread(f"RE: PO {p.po_num} {p.material} - re-test", p) \
        .say(1, "them", f"Re-test passed. The entire PO releases for {short(p.promised)} delivery.") \
        .say(1, "us", "Great, thanks.")
    defects.append({"id": "EML-004", "type": "hold_then_released", "ch_tag": "CH7", "thread": "EML-T014",
                    "description": f"{p.po_line_id}: a quality hold on about {held} {p.uom}, cancelled by a later message "
                                   f"({(as_of - timedelta(days=1)).isoformat()}): re-test passed, whole PO on {p.promised.isoformat()}.",
                    "erp_promised_date": p.promised.isoformat()})

    # PO-4007: terms for a repeat order (abbreviated supplier name)
    p = lines["PO-4007"]
    b.thread(f"PO{p.po_num} bal and terms", p) \
        .say(7, "them", f"PO{p.po_num} bal {p.balance} {p.uom}, ETA {short(p.promised)}. Price validity for repeat orders: till "
                        f"{short(as_of + timedelta(days=11))}, MOQ 250 {p.uom}, expedite fee INR 8,500 for <10 days.", supplier_name="KAV8") \
        .say(6, "us", "Thanks.") \
        .say(1, "them", f"ETA {short(p.promised)} holds.", supplier_name="KAV8")
    return b.threads, defects


def generate(db_path: Path, out_dir: Path, truth_path: Path, seed: int) -> None:
    as_of = date.fromisoformat(str(yaml.safe_load(DEFAULT_CONFIG.read_text())["as_of"]))
    lines = _lines(db_path)
    threads, defects = _build(lines, as_of, random.Random(seed))
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("EML-T*.json"):
        old.unlink()
    for t in threads:
        (out_dir / f"{t['thread_id']}.json").write_text(json.dumps(t, indent=2, ensure_ascii=False), encoding="utf-8")
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({
        "note": "Planted defects for the supplier emails only (DR-G7). Not the full DR-G4 truth schema.",
        "defects": defects}, indent=2), encoding="utf-8")
    messages = sum(len(t["messages"]) for t in threads)
    print(f"Wrote {len(threads)} email threads ({messages} messages) to {out_dir}")
    print(f"Wrote {truth_path} ({len(defects)} planted defects logged)")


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
