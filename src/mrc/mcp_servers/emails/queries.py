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

REPO_ROOT = Path(__file__).resolve().parents[4]
EMAILS_DIR = Path(os.environ.get("MRC_EMAILS_DIR", REPO_ROOT / "data/emails"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "emails"
MAX_ROWS = 100
SNIPPET_CHARS = 240
SEARCH_MODE_ENV = "MRC_DOC_SEARCH"  # the same switch as doc_store: "keyword" (default) or "hybrid" for the text sources

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_WEEK = r"(?:(w/c|w/e|week of|week ending|week commencing)\s+)?"
_PATTERNS = [  # (kind of writing, regex): the order matters only for overlapping spans, handled by `taken`
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("day_month", re.compile(rf"{_WEEK}\b{_DAY}\s+{_MONTH}\b", re.I)),
    ("month_day", re.compile(rf"{_WEEK}\b{_MONTH}\s+{_DAY}\b", re.I)),
    ("slash", re.compile(r"\b(\d{1,2})/(\d{1,2})\b")),
]
_WEEKDAYS = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat|sun)(?:day)?"
_VAGUE = re.compile(
    rf"\b(?:by|on|until|before|next|this)\s+{_WEEKDAYS}\b|\b(?:next|this)\s+(?:week|month)\b|\bend of (?:the )?(?:week|month)\b|"
    rf"\bmid[- ]\w+\b|\basap\b|\bsoon\b|\btomorrow\b|\bshortly\b|\bin a few days\b|\bwill revert\b", re.I)
_CUES = {
    "hedging": re.compile(r"\b(should|hopefully|tentative(?:ly)?|approx(?:imately)?|about|expect(?:ed)?|likely|probably|"
                          r"may|might|aim(?:ing)?|try(?:ing)?|will confirm|will advise|pending)\b", re.I),
    "correction": re.compile(r"\b(disregard|correction|corrected|revised|apolog\w+|ignore our earlier|ignore my earlier|"
                             r"no longer|instead|cancel(?:led)?|supersede\w*)\b", re.I),
    "condition": re.compile(r"\b(if|only if|unless|subject to|provided|once|otherwise|conditional)\b", re.I),
}
_PO_RE = re.compile(r"\bP\.?O\.?[\s\-]*(\d{4})\b", re.I)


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
    return set(_PO_RE.findall(text))


def _normalise_po(po: str) -> str | None:
    """'PO-4001', 'PO4001', 'P.O. 4001', 'PO-4001-1' or '4001' -> '4001'."""
    m = re.search(r"(\d{4})", po)
    return m.group(1) if m else None


def _thread_pos(t: dict[str, Any]) -> set[str]:
    return _po_numbers(t["subject"] + "\n" + "\n".join(m["body"] for m in t["messages"]))


# ---- what code can find in a message -------------------------------------------------------------

def _year_for(month: int, day: int, sent: date) -> date | None:
    """The date written, with the year inferred from the day it was sent: this year, or the nearest year if that is far off."""
    try:
        d = date(sent.year, month, day)
    except ValueError:
        return None
    if d < sent - timedelta(days=180):
        d = date(sent.year + 1, month, day)
    elif d > sent + timedelta(days=185):
        d = date(sent.year - 1, month, day)
    return d


def _sentence(text: str, start: int, end: int) -> str:
    left = max(text.rfind(".", 0, start), text.rfind("\n", 0, start), text.rfind("!", 0, start), text.rfind("?", 0, start))
    right_candidates = [i for i in (text.find(c, end) for c in ".\n!?") if i != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return " ".join(text[left + 1:right + 1].split())


def mentioned_dates(text: str, sent: date) -> list[dict[str, Any]]:
    """Dates written in `text`, as ISO, in the order they appear. Lines starting with '>' are quoted earlier mail."""
    found, offset = [], 0
    for line in text.splitlines(keepends=True):
        quoted = line.lstrip().startswith(">")
        body = line.lstrip().lstrip(">").strip() if quoted else line
        taken: list[tuple[int, int]] = []
        for kind, rx in _PATTERNS:
            for m in rx.finditer(body):
                if any(m.start() < e and s < m.end() for s, e in taken):
                    continue
                g, assumption, marker = m.groups(), [], None
                if kind == "iso":
                    d = date(int(g[0]), int(g[1]), int(g[2]))
                elif kind == "slash":
                    a, b = int(g[0]), int(g[1])
                    d = _year_for(b, a, sent)
                    if a <= 12 and b <= 12 and a != b:
                        assumption.append(f"{m.group(0)} read as day/month")
                elif kind == "day_month":
                    marker, day, mon = g[0], int(g[1]), _MONTHS[g[2][:3].lower()]
                    d = _year_for(mon, day, sent)
                else:
                    marker, mon, day = g[0], _MONTHS[g[1][:3].lower()], int(g[2])
                    d = _year_for(mon, day, sent)
                if d is None:
                    continue
                if kind != "iso":
                    assumption.append(f"year taken as {d.year} from the send date")
                taken.append((m.start(), m.end()))
                found.append((offset + m.start(), {
                    "date": d.isoformat(), "text": m.group(0), "kind": (marker or "date").replace(" ", "_").lower() if marker else "date",
                    "in_quote": quoted, "sentence": _sentence(body, m.start(), m.end()), "assumed": assumption}))
        offset += len(line)
    return [item for _, item in sorted(found, key=lambda p: p[0])]


def _vague(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        quoted = line.lstrip().startswith(">")
        body = line.lstrip().lstrip(">").strip() if quoted else line
        out += [{"text": m.group(0), "in_quote": quoted, "sentence": _sentence(body, m.start(), m.end())} for m in _VAGUE.finditer(body)]
    return out


def _cues(text: str) -> dict[str, list[str]]:
    own = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    return {k: sorted({m.group(0).lower() for m in rx.finditer(own)}) for k, rx in _CUES.items() if rx.search(own)}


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


def search_mode() -> str:
    return "hybrid" if os.environ.get(SEARCH_MODE_ENV, "keyword").lower() == "hybrid" else "keyword"


def search_emails(query: str, po_id: str | None = None) -> dict[str, Any]:
    """Search message text and subjects: keyword (ranked by how many query words a message holds) or, with
    MRC_DOC_SEARCH=hybrid, BM25 plus vector search. Optionally only threads about one purchase order."""
    terms = [x for x in re.findall(r"\w+", query.lower()) if len(x) > 1]
    if not terms:
        return _error("empty", "query has no searchable words")
    number = _normalise_po(po_id) if po_id else None
    entries = [(t, m) for t in _threads() if number is None or number in _thread_pos(t) for m in t["messages"]]
    if not entries:
        return _error("not_found", f"no threads for {po_id!r}")
    texts = [f"{t['subject']} {m['from_name']}: {m['body']}" for t, m in entries]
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
        rows.append({"message_id": m["message_id"], "thread_id": t["thread_id"], "sent_at": m["sent_at"], "from_name": m["from_name"],
                     "subject": m["subject"], "snippet": " ".join(m["body"].split())[:SNIPPET_CHARS],
                     "score": round(score, 4) if isinstance(score, float) else score, **extra})
    return _ok(f"search~'{query}'", rows, ["snippets only; use get_thread for the full text and the dates found in it"], len(scored) > MAX_ROWS)
