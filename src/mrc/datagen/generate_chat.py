"""Seeded generator for internal chat and meeting minutes (DR-G1, DR-G2, DR-G7; CH2, CH3, CH7, CH9; project.md D34).

Deliberately small: 6 chat threads (25 messages) and 4 sets of minutes, one JSON file each in data/chat/. Facts are read from
the ERP database, so the chat agrees with SQL except where a defect is planted on purpose. People write in shorthand, with
typos, without owners for their action items, and without finishing the conversation.

Planted items (logged to data/truth/chat_defects.json for src/mrc/eval/ only):
  - CHT-001 (CH2, CH3): QA puts 250 pcs of MAT-0222 on hold at STORE-A (the ERP shows no hold there), then clears all but 40 pcs
    two days later. The ERP hold is never updated. The latest note is 40 pcs; usable stock is on hand less that hold and the
    holds the ERP still shows elsewhere. The hold is small enough that every line that needs MAT-0222 stays covered.
  - CHT-002 (CH13): a project manager asks for 50 pcs of the same material to be "kept aside" for Gamma. It is never confirmed
    and no reservation exists in the ERP: an unconfirmed chat request is not a reservation.
  - CHT-003 (CH3): STORE-B recounts MAT-0206 on 18 Oct and the count matches the ERP: a fresh physical count for a row whose
    other records are old.
  - CHT-004: an expedite fee for PO-4005 needs approval; nobody knows who approves and the thread ends unanswered (it agrees
    with the email: no approval was given). Two minute-sets carry action items with no owner.
  - CHT-005 (CH9): Delta's BOM is "still with design": the missing BOM is explained, not filled.
  - CHT-006 (CH7): hearsay in #general that PO-4001 slipped to 24 Nov, confirmed from the supplier's mail.
  - Shorthand and typos throughout ("SS fast M10 var22", "TB 4P", "pls", "u").

Usage:
    python -m mrc.datagen.generate_chat --config configs/world.yaml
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
DEFAULT_OUT_DIR = REPO_ROOT / "data/chat"
DEFAULT_TRUTH = REPO_ROOT / "data/truth/chat_defects.json"

SHARED_MATERIAL = "MAT-0222"  # on two BOMs, no PO, no reservation, wide margin: a hold on it cannot flip a verdict
HOLD_FIRST_QTY = 250          # pcs QA first puts on hold
HOLD_AFTER_QTY = 40           # pcs still on hold after the retest
VERBAL_RESERVATION_QTY = 50   # pcs a PM asks to keep aside, never confirmed
RECOUNT_MATERIAL = "MAT-0206"
RECOUNT_STORE = "STORE-B"

PEOPLE = {"ramesh": ("Ramesh (Stores A)", "storekeeper"), "priya": ("Priya (Planner)", "planner"), "anita": ("Anita (QA)", "qa"),
          "vikram": ("Vikram (PM Gamma)", "pm"), "suresh": ("Suresh (Stores B)", "storekeeper"), "meera": ("Meera (PM Delta)", "pm")}


def _short(d: date) -> str:
    return f"{d.day} {d.strftime('%b')}"


class World:
    def __init__(self, db_path: Path) -> None:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        self.material = {r["material_id"]: r["name"] for r in conn.execute("SELECT material_id, name FROM materials")}
        self.stock = {(r["material_id"], r["store_id"]): r for r in conn.execute("SELECT * FROM stock")}
        self.milestone = {r["project_id"]: r["due_date"] for r in conn.execute("SELECT project_id, due_date FROM project_milestones")}
        self.po_promised = {r["po_line_id"]: r["promised_date"] for r in conn.execute("SELECT po_line_id, promised_date FROM po_lines")}
        conn.close()


class Chat:
    def __init__(self, as_of: date, rng: random.Random) -> None:
        self.as_of, self.rng = as_of, rng
        self.threads: list[dict[str, Any]] = []

    def thread(self, channel: str) -> "Thread":
        t = Thread(self, f"CHT-T{len(self.threads) + 1:03d}", channel)
        self.threads.append(t.data)
        return t


class Thread:
    def __init__(self, chat: Chat, thread_id: str, channel: str) -> None:
        self.chat = chat
        self.last: datetime | None = None  # a reply is never sent before the message before it
        self.data: dict[str, Any] = {"thread_id": thread_id, "channel": channel, "messages": []}

    def say(self, days_before: int, who: str, text: str, *, hour: int | None = None) -> "Thread":
        n = len(self.data["messages"]) + 1
        sent = datetime.combine(self.chat.as_of - timedelta(days=days_before), datetime.min.time()) + timedelta(
            hours=hour if hour is not None else self.chat.rng.randint(8, 18), minutes=self.chat.rng.randint(0, 59))
        if self.last is not None and sent <= self.last:
            sent = self.last + timedelta(minutes=self.chat.rng.randint(5, 90))
        self.last = sent
        author, role = PEOPLE[who]
        self.data["messages"].append({"message_id": f"{self.data['thread_id']}-M{n}", "sent_at": sent.isoformat(timespec="minutes"),
                                      "author": author, "role": role, "text": text})
        return self


def _minutes(as_of: date, w: World) -> list[dict[str, Any]]:
    d = lambda n: as_of - timedelta(days=n)
    gamma, alpha = w.milestone.get("PRJ-1002", ""), w.milestone.get("PRJ-1000", "")
    sets = [
        ("MIN-001", "Weekly project review", d(14), ["Priya", "Vikram", "Meera", "Ramesh"],
         f"Discussion:\n- Alpha is on track for dispatch {_short(date.fromisoformat(alpha))}.\n"
         f"- Gamma dispatch {_short(date.fromisoformat(gamma))} is tight; critical lines to be checked.\n"
         "- Delta BOM still not in the system.\n"
         "Actions:\n- Action: check Gamma critical lines (owner: Priya)\n- Action: confirm expedite options with suppliers"),
        ("MIN-002", "Weekly project review", d(7), ["Priya", "Vikram", "Meera", "Suresh"],
         "Discussion:\n- Gamma still tight, two lines under watch.\n- Delta BOM is with design, expected next week.\n"
         "- Beta on track.\nActions:\n- Action: chase design for the Delta BOM (owner: Meera)\n- Action: review reservations across projects"),
        ("MIN-003", "QA and stores sync", d(3), ["Anita", "Ramesh", "Priya"],
         f"Discussion:\n- {w.material[SHARED_MATERIAL]}: {HOLD_FIRST_QTY} pcs on QA hold at STORE-A (rust on box 3), retest pending.\n"
         "- STORE-B recounted terminal blocks, count matches the system.\n"
         "Actions:\n- Action: QA retest of the held fasteners by Sun (owner: Anita)\n- Action: update the ERP quality hold"),
        ("MIN-004", "Weekly project review", d(0), ["Priya", "Vikram", "Meera", "Anita"],
         f"Discussion:\n- Gamma is at risk for {_short(date.fromisoformat(gamma))}: cable gland PG16 (var 4) and aluminium sheet 3mm (var 5) are short.\n"
         f"- The sheet PO lands {_short(date.fromisoformat(w.po_promised['PO-4005-1']))}, a day after the dispatch date.\n"
         f"- Expedite fee for the sheet PO needs approval; not decided.\n- Fasteners: QA retest done, {HOLD_AFTER_QTY} pcs still on hold.\n"
         "Actions:\n- Action: decide on the expedite for the sheet PO\n- Action: ask the gland supplier to pull in the PO (owner: Priya)"),
    ]
    return [{"minutes_id": mid, "title": title, "meeting_date": md.isoformat(), "attendees": att, "body": body}
            for mid, title, md, att, body in sets]


def _build(w: World, as_of: date, rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    c, defects = Chat(as_of, rng), []
    mat = w.material[SHARED_MATERIAL]
    c.thread("#stores-a") \
        .say(5, "ramesh", f"QA tagged {HOLD_FIRST_QTY} pcs SS fast M10 (var22) on hold - rust marks on box 3. dont issue till QA clears") \
        .say(5, "priya", "ok noted. is that all the stock in A?") \
        .say(4, "ramesh", f"no only box 1-3, {HOLD_FIRST_QTY} pcs. rest is fine") \
        .say(2, "anita", f"retested. cleared all except {HOLD_AFTER_QTY} pcs (box 3). release the rest to stores") \
        .say(2, "ramesh", f"ok released {HOLD_FIRST_QTY - HOLD_AFTER_QTY}. {HOLD_AFTER_QTY} pcs still on QA hold") \
        .say(1, "priya", "thx, will update ERP hold tomorrow")
    store_a = w.stock[(SHARED_MATERIAL, "STORE-A")]
    defects.append({"id": "CHT-001", "type": "hold_in_chat_not_in_erp", "ch_tag": "CH2", "thread": "CHT-T001", "material_id": SHARED_MATERIAL,
                    "description": f"{SHARED_MATERIAL} at STORE-A: ERP hold {store_a['qty_quality_hold']}, chat holds {HOLD_FIRST_QTY} pcs then, after "
                                   f"the retest, {HOLD_AFTER_QTY} pcs. Latest note: {HOLD_AFTER_QTY}. The ERP was never updated.",
                    "erp_hold_store_a": store_a["qty_quality_hold"], "first_hold": HOLD_FIRST_QTY, "latest_hold": HOLD_AFTER_QTY})
    c.thread("#planning") \
        .say(6, "vikram", f"need {VERBAL_RESERVATION_QTY} pcs of the M10 SS (22) kept aside for Gamma pls, can u reserve") \
        .say(6, "priya", "will check, Alpha also needs them") \
        .say(5, "vikram", "can u confirm today?") \
        .say(4, "priya", "talking to Alpha PM, will revert") \
        .say(2, "vikram", "any update?")
    defects.append({"id": "CHT-002", "type": "unconfirmed_reservation_request", "ch_tag": "CH13", "thread": "CHT-T002", "material_id": SHARED_MATERIAL,
                    "description": f"A request to keep {VERBAL_RESERVATION_QTY} pcs aside for Gamma is never confirmed; no ERP reservation exists."})
    row = w.stock[(RECOUNT_MATERIAL, RECOUNT_STORE)]
    c.thread("#stores-b") \
        .say(1, "suresh", f"recounted TB 4P (var6) today (18 Oct) - {row['qty_on_hand']} pcs on shelf, matches system") \
        .say(1, "priya", "great thx")
    defects.append({"id": "CHT-003", "type": "fresh_count_confirms_erp", "ch_tag": "CH3", "thread": "CHT-T003", "material_id": RECOUNT_MATERIAL,
                    "description": f"{RECOUNT_STORE} recounted {RECOUNT_MATERIAL} on {(as_of - timedelta(days=1)).isoformat()}: {row['qty_on_hand']}, equal to the ERP."})
    c.thread("#proj-delta") \
        .say(4, "meera", "design still finalising Delta BOM, will upload by next Fri") \
        .say(4, "priya", "ok i cant plan any material till the BOM is in") \
        .say(3, "meera", f"understood. dispatch {_short(date.fromisoformat(w.milestone['PRJ-1003']))} is still on the contract")
    defects.append({"id": "CHT-005", "type": "missing_bom_explained", "ch_tag": "CH9", "thread": "CHT-T004",
                    "description": "PRJ-1003's BOM is 'still with design': the reason it is missing, not a substitute for it."})
    c.thread("#expedite") \
        .say(4, "priya", "supplier for 4005 (Precision Comp) can deliver 2 Nov instead of 4 Nov if we pay INR 12k expedite. who approves this?") \
        .say(3, "vikram", "i think Rakesh signs these? not sure") \
        .say(3, "priya", "will ask finance") \
        .say(2, "vikram", "need a decision by Wed") \
        .say(0, "priya", "no answer yet")
    defects.append({"id": "CHT-004", "type": "unowned_decision_unanswered", "ch_tag": "CH7", "thread": "CHT-T005",
                    "description": "The expedite fee for PO-4005 has no known approver and no decision; MIN-003 and MIN-004 each carry action items "
                                   "with no owner."})
    c.thread("#general") \
        .say(3, "ramesh", "forklift 2 down for service till tue") \
        .say(1, "meera", "heard the PO4001 plate is delayed to 24th?") \
        .say(1, "priya", "yes supplier mailed, 24 Nov final") \
        .say(0, "ramesh", "ok")
    defects.append({"id": "CHT-006", "type": "hearsay_confirmed_by_mail", "ch_tag": "CH7", "thread": "CHT-T006",
                    "description": "Hearsay that PO-4001 slipped to 24 Nov; the supplier's mail says the same (EML-001)."})
    return c.threads, _minutes(as_of, w), defects


def generate(db_path: Path, out_dir: Path, truth_path: Path, seed: int) -> None:
    as_of = date.fromisoformat(str(yaml.safe_load(DEFAULT_CONFIG.read_text())["as_of"]))
    threads, minutes, defects = _build(World(db_path), as_of, random.Random(seed))
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("CHT-T*.json"), *out_dir.glob("MIN-*.json")]:
        old.unlink()
    for t in threads:
        (out_dir / f"{t['thread_id']}.json").write_text(json.dumps(t, indent=2, ensure_ascii=False), encoding="utf-8")
    for m in minutes:
        (out_dir / f"{m['minutes_id']}.json").write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps({"note": "Planted defects for the internal chat and minutes only (DR-G7). Not the full DR-G4 truth schema.",
                                      "defects": defects}, indent=2), encoding="utf-8")
    print(f"Wrote {len(threads)} chat threads ({sum(len(t['messages']) for t in threads)} messages) and {len(minutes)} minute-sets to {out_dir}")
    print(f"Wrote {truth_path} ({len(defects)} planted defects logged)")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--truth", type=Path, default=DEFAULT_TRUTH)
    args = parser.parse_args()
    generate(args.db, args.out_dir, args.truth, int(yaml.safe_load(args.config.read_text())["seed"]))


if __name__ == "__main__":
    main()
