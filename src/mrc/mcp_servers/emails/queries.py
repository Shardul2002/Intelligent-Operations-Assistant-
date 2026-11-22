"""Read-only query functions for the supplier emails (requirements.md section 8.2, CH7, CH3, CH1; project.md D33).

Plain Python, no MCP dependency, so they can be unit tested directly. server.py wraps each function as an MCP tool.

Same envelope as the other sources:
    {"source_id", "location", "as_of", "count", "truncated", "rows", "warnings"}  on success
    {"source_id", "error": {"code", "message"}}                                   on failure

Each thread is one JSON file in data/emails/. The server returns the raw message text and adds only what code can find with
certainty, per message: the dates written in it (normalised to ISO, with the sentence they sit in, whether they sit in quoted
earlier mail, and what was assumed to read them), vague time phrases that are NOT dates ("by Friday", "next week"), and cue
words (hedging, correction, condition). These locate and flag; they do not judge. Whether a date is a promise, a hope, an
offer or history is the reader's call (the rulebook ranks firm over hedged, and the latest firm statement over an earlier one).
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from mrc.mcp_servers.textmeta import cue_words as _cues
from mrc.mcp_servers.textmeta import mentioned_dates, po_numbers
from mrc.mcp_servers.textmeta import vague_phrases as _vague

REPO_ROOT = Path(__file__).resolve().parents[4]
EMAILS_DIR = Path(os.environ.get("MRC_EMAILS_DIR", REPO_ROOT / "data/emails"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "emails"
MAX_ROWS = 100
SNIPPET_CHARS = 240
SEARCH_MODE_ENV = "MRC_DOC_SEARCH"  # the same switch as doc_store: "keyword" (default) or "hybrid" for the text sources



def _as_of() -> str:
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _ok(location: str, rows: list[dict[str, Any]], warnings: list[str], truncated: bool = False) -> dict[str, Any]:
    if not rows:
        return _error("empty", f"no rows for {location}")
    return {"source_id": SOURCE_ID, "location": location, "as_of": _as_of(), "count": len(rows),
            "truncated": truncated, "rows": rows, "warnings": warnings}


def _threads() -> list[dict[str, Any]]:
    out = []
    for path in sorted(EMAILS_DIR.glob("EML-T*.json")):
        t = json.loads(path.read_text(encoding="utf-8"))
        t["messages"].sort(key=lambda m: m["sent_at"])
        out.append(t)
    return out


def _po_numbers(text: str) -> set[str]:
    return po_numbers(text)


def _normalise_po(po: str) -> str | None:
    """'PO-4001', 'PO4001', 'P.O. 4001', 'PO-4001-1' or '4001' -> '4001'."""
    m = re.search(r"(\d{4})", po)
    return m.group(1) if m else None


def _thread_pos(t: dict[str, Any]) -> set[str]:
    return _po_numbers(t["subject"] + "\n" + "\n".join(m["body"] for m in t["messages"]))


def _message_row(t: dict[str, Any], m: dict[str, Any]) -> dict[str, Any]:
    sent = datetime.fromisoformat(m["sent_at"]).date()
    return {
        "message_id": m["message_id"], "thread_id": t["thread_id"], "sent_at": m["sent_at"], "direction": m["direction"],
        "from_name": m["from_name"], "from_addr": m["from_addr"], "to_name": m["to_name"], "subject": m["subject"],
        "body": m["body"], "has_quoted_text": any(l.lstrip().startswith(">") for l in m["body"].splitlines()),
        "mentioned_dates": mentioned_dates(m["body"], sent), "vague_time_phrases": _vague(m["body"]), "cues": _cues(m["body"]),
    }


def _summary(t: dict[str, Any]) -> dict[str, Any]:
    msgs = t["messages"]
    return {"thread_id": t["thread_id"], "subject": t["subject"], "message_count": len(msgs), "first_sent_at": msgs[0]["sent_at"],
            "last_sent_at": msgs[-1]["sent_at"], "last_from": msgs[-1]["from_name"], "last_direction": msgs[-1]["direction"],
            "purchase_orders": sorted(f"PO-{n}" for n in _thread_pos(t))}


# ---- tools --------------------------------------------------------------------------------------

def list_threads_for_po(po_id: str) -> dict[str, Any]:
    number = _normalise_po(po_id)
    if number is None:
        return _error("not_found", f"'{po_id}' does not look like a purchase order number")
    rows = [_summary(t) for t in _threads() if number in _thread_pos(t)]
    rows.sort(key=lambda r: r["last_sent_at"], reverse=True)
    return _ok(f"threads:PO-{number}", rows, ["PO numbers are matched in subjects and bodies, written as PO 4001, PO-4001, P.O. 4001 or PO4001"])


def get_thread(thread_id: str) -> dict[str, Any]:
    for t in _threads():
        if t["thread_id"].lower() == thread_id.strip().lower():
            rows = [_message_row(t, m) for m in t["messages"]]
            warnings = ["messages are in send order; the newest statement does not always stand alone, read the whole thread"]
            if any(r["has_quoted_text"] for r in rows):
                warnings.append("some messages quote earlier mail (lines starting '>'); dates in quotes are marked in_quote")
            if any(a for r in rows for d in r["mentioned_dates"] for a in d["assumed"]):
                warnings.append("dates written without a year, or as day/month, were read with the assumptions listed per date")
            return _ok(f"thread:{t['thread_id']}", rows, warnings)
    return _error("not_found", f"no thread '{thread_id}'")


def _index_entries(number: str | None = None) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[str]]:
    """The messages (of one PO's threads, or all) and the text each is indexed by."""
    entries = [(t, m) for t in _threads() if number is None or number in _thread_pos(t) for m in t["messages"]]
    return entries, [f"{t['subject']} {m['from_name']}: {m['body']}" for t, m in entries]


def index_texts() -> list[str]:
    """Every text the hybrid search indexes, for warming the embedding cache."""
    return _index_entries()[1]


def search_mode() -> str:
    return "hybrid" if os.environ.get(SEARCH_MODE_ENV, "keyword").lower() == "hybrid" else "keyword"


def search_emails(query: str, po_id: str | None = None) -> dict[str, Any]:
    """Search message text and subjects: keyword (ranked by how many query words a message holds) or, with
    MRC_DOC_SEARCH=hybrid, BM25 plus vector search. Optionally only threads about one purchase order."""
    terms = [x for x in re.findall(r"\w+", query.lower()) if len(x) > 1]
    if not terms:
        return _error("empty", "query has no searchable words")
    number = _normalise_po(po_id) if po_id else None
    entries, texts = _index_entries(number)
    if not entries:
        return _error("not_found", f"no threads for {po_id!r}")
    scored: list[tuple[float, int, dict[str, Any]]] = []
    if search_mode() == "hybrid":
        from mrc.retrieval.hybrid import HybridIndex

        for hit in HybridIndex(texts).search(query, k=10):
            scored.append((hit.score, hit.index, {"ranked_by": {"bm25": hit.bm25_rank, "vector": hit.vector_rank}}))
    else:
        for i, text in enumerate(texts):
            n = sum(1 for x in terms if x in text.lower())
            if n:
                scored.append((n, i, {}))
        scored.sort(key=lambda s: (-s[0], entries[s[1]][1]["sent_at"]))
    rows = []
    for score, i, extra in scored[:MAX_ROWS]:
        t, m = entries[i]
        number = next(n for n, x in enumerate(t["messages"], start=1) if x["message_id"] == m["message_id"])
        rows.append({"message_id": m["message_id"], "thread_id": t["thread_id"], "sent_at": m["sent_at"], "from_name": m["from_name"],
                     "message_number": number, "thread_message_count": len(t["messages"]), "subject": m["subject"], "snippet": " ".join(m["body"].split())[:SNIPPET_CHARS],
                     "score": round(score, 4) if isinstance(score, float) else score, **extra})
    return _ok(f"search~'{query}'", rows, ["snippets only; use get_thread for the full text and the dates found in it; a message may be followed by later ones "
                                  "in its thread (message_number of thread_message_count) that change its meaning"], len(scored) > MAX_ROWS)
